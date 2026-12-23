"""Scripted Brain for graph and CLI tests: no LLM calls."""

from __future__ import annotations

from agent.state import ParsedCommand
from core.schemas import CategoryPick


class FakeBrain:
    def __init__(self, commands: list[ParsedCommand], category: str = "hang_hoa_mua_vao", conf: float = 0.95,
                 sql_drafts: list = (), answers: list = (), rewrites: list = ()):
        self.commands = list(commands)
        self.rewrites = list(rewrites)  # str, one per condense call
        self.condense_calls: list[dict] = []
        self.sql_drafts = list(sql_drafts)  # SqlDraft or Exception, one per gen_sql call
        self.answers = list(answers)  # str or Exception, one per answer_report call
        self.sql_calls: list[dict] = []
        self.answer_calls: list[dict] = []
        self.pick = CategoryPick(name=category, confidence=conf)
        self.classify_calls = 0
        self.texts: list[str] = []

    async def condense(self, history, text):
        self.condense_calls.append({"history": history, "text": text})
        return self._next(self.rewrites)

    async def parse_intent(self, text: str) -> ParsedCommand:
        self.texts.append(text)
        return self._next(self.commands)

    async def classify(self, invoice, categories):
        self.classify_calls += 1
        return self.pick

    @staticmethod
    def _next(items: list):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def gen_sql(self, question, periods, schema, dialect, previous):
        self.sql_calls.append({"question": question, "periods": periods, "schema": schema, "dialect": dialect,
                               "previous": previous})
        return self._next(self.sql_drafts)

    async def answer_report(self, question, explain, table, mode):
        self.answer_calls.append({"question": question, "explain": explain, "table": table, "mode": mode})
        return self._next(self.answers)
