"""LLM brain: intent parsing and category picking only (spec 5.5). Numbers never go through here."""

from __future__ import annotations

from pathlib import Path

from langchain_openai import ChatOpenAI

from agent.state import ParsedCommand
from config import Settings
from core.schemas import CategoryPick, Invoice

PROMPTS = Path(__file__).resolve().parent / "prompts"
MAX_ITEMS = 20
MAX_ITEM_CHARS = 80


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def classify_payload(invoice: Invoice) -> dict:
    """Only seller name and item names leave the machine; no tax ids, no amounts."""
    items = [f"- {(line.description or '')[:MAX_ITEM_CHARS]}" for line in invoice.lines[:MAX_ITEMS]]
    return {"seller_name": (invoice.seller_name or "")[:MAX_ITEM_CHARS], "items": "\n".join(items) or "-"}


class OpenAIBrain:
    def __init__(self, settings: Settings, categories: list[str]):
        def llm(name: str) -> ChatOpenAI:  # name = generation name in traces
            return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key,
                              model=settings.llm_model, temperature=0, name=name)

        self._intent = llm("parse-intent").with_structured_output(ParsedCommand, method="function_calling")
        self._category = llm("classify-category").with_structured_output(CategoryPick, method="function_calling")
        self._categories = ", ".join(categories)

    async def parse_intent(self, text: str) -> ParsedCommand:
        return await self._intent.ainvoke(_prompt("parse_intent").format(text=text, categories=self._categories))

    async def classify(self, invoice: Invoice, categories: list[str]) -> CategoryPick:
        prompt = _prompt("classify").format(categories=", ".join(categories), **classify_payload(invoice))
        return await self._category.ainvoke(prompt)
