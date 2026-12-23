"""Ledger StateGraph (spec 5.5): file + typed command -> checks -> gate -> write or human review."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from agent.mcp_client import call_tool, tool_error_code
from agent.nodes import Nodes
from agent.state import AgentState, Brain, ToolCaller, ToolFailure, TransientToolError
from config import Settings


# Pydantic types stored in checkpoints; anything else is refused when a checkpoint is read back.
STATE_TYPES = [
    ("agent.state", "ParsedCommand"),
    ("core.schemas", "Invoice"),
    ("core.schemas", "InvoiceLine"),
    ("core.schemas", "CategoryPick"),
    ("core.schemas", "CheckResult"),
    ("core.periods", "DateRange"),
]


def make_caller(tools: dict[str, BaseTool]) -> ToolCaller:
    """Adapt MCP tools to the graph's (name, args) caller; tool errors become ToolFailure(code)."""

    async def call(name: str, args: dict) -> Any:
        try:
            return await call_tool(tools[name], args)
        except Exception as e:  # adapter raises its own error types carrying "CODE: message"
            raise ToolFailure(tool_error_code(e), str(e)) from e

    return call


def build_graph(tools: dict[str, BaseTool] | ToolCaller, brain: Brain, settings: Settings, checkpointer,
                qa=None, today=None):
    """tools: MCP tools by name (production) or a (name, args) caller (tests)."""
    call = make_caller(tools) if isinstance(tools, dict) else tools
    n = Nodes(call, brain, settings, qa=qa, today=today)
    retry = RetryPolicy(max_attempts=3, retry_on=TransientToolError)
    g = StateGraph(AgentState)
    g.add_node("parse_intent", n.parse_intent)
    g.add_node("clarify", n.clarify)
    g.add_node("cancel", n.cancel)
    g.add_node("extract", n.extract)
    g.add_node("check_duplicate", n.check_duplicate, retry_policy=retry)
    g.add_node("validate", n.validate)
    g.add_node("classify", n.classify)
    g.add_node("gate", n.gate)
    g.add_node("human_review", n.human_review)
    g.add_node("find_entry", n.find_entry, retry_policy=retry)
    g.add_node("write", n.write, retry_policy=retry)
    g.add_node("qa_agent", n.qa_agent)
    g.add_node("gen_sql", n.gen_sql)
    g.add_node("run_sql", n.run_sql)
    g.add_node("answer_report", n.answer_report)
    g.add_node("reply", n.reply)

    g.add_edge(START, "parse_intent")
    g.add_conditional_edges("parse_intent", n.route_intent,
                            ["reply", "clarify", "cancel", "extract", "find_entry", "qa_agent", "gen_sql"])
    g.add_edge("clarify", "parse_intent")
    g.add_edge("cancel", "reply")
    g.add_conditional_edges("extract", n.after_extract, ["reply", "check_duplicate"])
    g.add_conditional_edges("check_duplicate", n.after_duplicate, ["reply", "validate"])
    g.add_conditional_edges("validate", n.after_validate, ["classify", "gate"])
    g.add_edge("classify", "gate")
    g.add_conditional_edges("gate", n.after_gate, ["write", "human_review", "reply"])
    g.add_conditional_edges("human_review", n.after_review, ["write", "check_duplicate", "reply"])
    g.add_conditional_edges("find_entry", n.after_find, ["human_review", "clarify", "cancel", "reply"])
    g.add_edge("write", "reply")
    g.add_edge("qa_agent", "reply")
    g.add_edge("gen_sql", "run_sql")
    g.add_conditional_edges("run_sql", n.after_sql, ["gen_sql", "answer_report", "reply"])
    g.add_edge("answer_report", "reply")
    g.add_edge("reply", END)
    if checkpointer is not None:
        checkpointer.serde = JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)
    return g.compile(checkpointer=checkpointer)
