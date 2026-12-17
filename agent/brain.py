"""LLM brain: intent parsing and category picking only (spec 5.5). Numbers never go through here."""

from __future__ import annotations

from pathlib import Path

from langchain_openai import ChatOpenAI

from agent.state import ParsedCommand, SqlDraft
from config import Settings
from core.periods import DateRange
from core.schemas import CategoryPick, Invoice

PROMPTS = Path(__file__).resolve().parent / "prompts"
MAX_ITEMS = 20
MAX_ITEM_CHARS = 80


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def fence(text: str) -> str:
    """Untrusted text goes inside <tag>...</tag> in prompts: escape angle brackets so it cannot close the tag."""
    return text.replace("<", "&lt;").replace(">", "&gt;")


def classify_payload(invoice: Invoice) -> dict:
    """Only seller name and item names leave the machine; no tax ids, no amounts."""
    items = [f"- {fence((line.description or '')[:MAX_ITEM_CHARS])}" for line in invoice.lines[:MAX_ITEMS]]
    return {"seller_name": fence((invoice.seller_name or "")[:MAX_ITEM_CHARS]), "items": "\n".join(items) or "-"}


class OpenAIBrain:
    def __init__(self, settings: Settings, categories: list[str]):
        def llm(name: str) -> ChatOpenAI:  # name = generation name in traces
            return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key,
                              model=settings.llm_model, temperature=0, name=name)

        self._intent = llm("parse-intent").with_structured_output(ParsedCommand, method="function_calling")
        self._category = llm("classify-category").with_structured_output(CategoryPick, method="function_calling")
        self._sql = llm("gen-sql").with_structured_output(SqlDraft, method="function_calling")
        self._answer = llm("answer-report")
        self._categories = ", ".join(categories)

    async def parse_intent(self, text: str) -> ParsedCommand:
        return await self._intent.ainvoke(_prompt("parse_intent").format(text=fence(text), categories=self._categories))

    async def classify(self, invoice: Invoice, categories: list[str]) -> CategoryPick:
        prompt = _prompt("classify").format(categories=", ".join(categories), **classify_payload(invoice))
        return await self._category.ainvoke(prompt)

    async def gen_sql(self, question: str, periods: list[DateRange], schema: str, dialect: str,
                      previous: tuple[str, str] | None) -> SqlDraft:
        ranges = "\n".join(f"- {p.text}: {p.date_from} đến {p.date_to}" for p in periods) or "- (câu hỏi không nêu)"
        prev = (f"Lần trước bạn viết:\n{previous[0]}\nLỗi: {previous[1]}\nHãy sửa." if previous else "(chưa có)")
        prompt = _prompt("gen_sql").format(dialect=dialect, schema=schema, periods=ranges, question=fence(question),
                                           previous=prev, categories=self._categories)
        return await self._sql.ainvoke(prompt)

    async def answer_report(self, question: str, explain: str, table: str, mode: str) -> str:
        prompt = _prompt(f"answer_report_{mode}").format(question=fence(question), explain=explain, table=table)
        msg = await self._answer.ainvoke(prompt)
        return str(msg.content).strip()
