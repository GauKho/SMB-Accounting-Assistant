"""Scripted Brain for graph and CLI tests: no LLM calls."""

from __future__ import annotations

from agent.state import ParsedCommand
from core.schemas import CategoryPick


class FakeBrain:
    def __init__(self, commands: list[ParsedCommand], category: str = "hang_hoa_mua_vao", conf: float = 0.95):
        self.commands = list(commands)
        self.pick = CategoryPick(name=category, confidence=conf)
        self.classify_calls = 0
        self.texts: list[str] = []

    async def parse_intent(self, text: str) -> ParsedCommand:
        self.texts.append(text)
        return self.commands.pop(0)

    async def classify(self, invoice, categories):
        self.classify_calls += 1
        return self.pick
