"""agent.brain._structured: a reply without the tool call (None) or with arguments outside the schema is tried once
more, then ModelReplyError; never an AttributeError further down the graph."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from agent.brain import ModelReplyError, _structured
from agent.state import ParsedCommand

pytestmark = pytest.mark.asyncio
CMD = ParsedCommand(intent="hoi_quy_dinh", confidence=0.9)


def _validation_error() -> ValidationError:
    class M(BaseModel):
        x: int

    try:
        M(x="a")
    except ValidationError as e:
        return e


class Scripted:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    async def ainvoke(self, prompt):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


async def test_second_try_after_a_reply_without_tool_call():
    r = Scripted(None, CMD)
    assert await _structured(r, "p", "parse_intent") == CMD and r.calls == 2


async def test_second_try_after_arguments_outside_the_schema():
    r = Scripted(_validation_error(), CMD)
    assert await _structured(r, "p", "parse_intent") == CMD and r.calls == 2


async def test_two_unusable_replies_raise_model_reply_error():
    r = Scripted(None, None)
    with pytest.raises(ModelReplyError, match="parse_intent"):
        await _structured(r, "p", "parse_intent")
    assert r.calls == 2


async def test_other_errors_are_not_retried():
    class RateLimit(Exception):
        status_code = 429

    r = Scripted(RateLimit("429"), CMD)
    with pytest.raises(RateLimit):
        await _structured(r, "p", "parse_intent")
    assert r.calls == 1
