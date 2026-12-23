"""qa_agent (spec 5.4): a ReAct agent over read-only tools, plus code checks on its answer."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Protocol

import httpx
import openai
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, Field

from agent.brain import fence
from core.periods import DateRange

PROMPT = (Path(__file__).parent / "prompts" / "qa_agent.md").read_text(encoding="utf-8")
MAX_MODEL_CALLS = 6

# Amounts: 1.250.000 / 1,250,000 / 1250000. Numbers glued to "/" (254/2026) are document numbers.
_SCALED_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(triệu|tỷ|nghìn)", re.IGNORECASE)
_SCALE = {"nghìn": 1_000, "triệu": 1_000_000, "tỷ": 1_000_000_000}
ID_KEYS = frozenset({"invoice_number"})  # may be cited as written ("hóa đơn số 78804725"), never as an amount
SOURCE_KEYS = frozenset({"subtotal", "vat_amount", "total_amount", "count", "total"})  # ids, MST, invoice no. are not
_NUMBER_RE = re.compile(r"(?<![\d/])\d{1,3}(?:[.,]\d{3})+(?![\d/])|(?<![\d/.,])\d{4,}(?![\d/])")


def default_model(settings):
    """The real chat model for qa_agent; its generations show up as "answer-question" in traces."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, model=settings.llm_model,
                      temperature=0, name="answer-question")


class TraLoi(BaseModel):
    """Câu trả lời cuối cho người dùng. Gọi đúng một lần, sau khi đã tra đủ."""

    answer: str = Field(description="câu trả lời bằng tiếng Việt cho người dùng")
    sources: list[str] = Field(default_factory=list, description=(
        "chunk_id của các đoạn search_rules mà câu trả lời dựa vào; để trống khi không dùng quy định"))


class QAResult(BaseModel):
    reply: str
    tools_used: list[str] = []
    outcome: str | None = None  # None, warn:UNSOURCED_NUMBER, warn:NO_CITATION, error:QA_LIMIT, error:LLM_UNAVAILABLE
    rule_queries: list[str] = []  # search_rules queries the agent wrote, in call order
    rule_hits: list[dict] = []  # {van_ban, dieu, khoan, chunk_id} of every passage search_rules returned
    rule_sources: list[str] = []  # chunk_ids the model gave as sources, as given (some may not be retrieved)


class QA(Protocol):
    async def answer(self, question: str, periods: list[DateRange], config: dict | None = None,
                     rules_first: bool = False) -> QAResult: ...


def _digits(token: str) -> str:
    return re.sub(r"[.,]", "", token)


def _text_numbers(text: str) -> set[str]:
    """Amounts written in a regulation passage ("5.000.000", "01 tỷ"), as integer strings."""
    out = {_digits(t) for t in _NUMBER_RE.findall(text)}
    out |= {str(round(float(n.replace(",", ".")) * _SCALE[u.lower()])) for n, u in _SCALED_RE.findall(text)}
    return out


def _collect(data, out: set, ids: set) -> None:
    if isinstance(data, dict):
        if isinstance(data.get("text"), str) and ("chunk_id" in data or "chunk_ids" in data):
            out |= _text_numbers(data["text"])  # a regulation passage (or its amending text) is a source too
        for k, v in data.items():
            if k in SOURCE_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                out.add(str(int(v)))
            elif k in ID_KEYS and isinstance(v, str):
                ids.add(v.lstrip("0"))
            else:
                _collect(v, out, ids)
    elif isinstance(data, list):
        for v in data:
            _collect(v, out, ids)


def _rule_hits(tool_outputs: list[str]) -> list[dict]:
    hits = []
    for out in tool_outputs:
        try:
            data = json.loads(out)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("van_ban") and item.get("dieu"):
                hits.append(item)
                # passages it refers to came with it: the answer may use and cite them
                hits += [r for r in item.get("dan_chieu") or [] if isinstance(r, dict) and r.get("van_ban") and r.get("dieu")]
    return hits


def cite_label(hit: dict) -> str:
    """"khoản 1 Điều 9 Nghị định 254/2026/NĐ-CP", "mục 2 Phụ lục Nghị định 254/2026/NĐ-CP"."""
    dieu = re.sub(r"^Điều\s+", "", str(hit.get("dieu") or ""))
    khoan = str(hit.get("khoan") or "")
    part = f"Điều {dieu}" if dieu[:1].isdigit() else dieu
    if khoan and khoan != "0":
        part = f"{'khoản' if dieu[:1].isdigit() else 'mục'} {khoan} {part}"
    return f"{part} {hit.get('van_ban') or ''}".strip()


_CHUNK_ID = r"\d+_\d{4}_[\w\-]+(?::(?:Phụ\s+lục|[\w.])+)+"  # 254_2026_ND-CP_713085:5:2, ..._713085:Phụ lục:3
_ID = rf"(?:chunk_ids?\s*:?\s*)?[\"']?{_CHUNK_ID}[\"']?"
_CHUNK_REF = re.compile(rf"\s*[(\[]\s*{_ID}(?:\s*[,;]\s*{_ID})*\s*[)\]]|{_ID}", re.IGNORECASE)
_EMPTY_BRACKETS = re.compile(r"\s*(?:\(\s*\)|\[\s*\])")
_LEFTOVER = re.compile(r"(?:nguồn(?:\s+tham\s+khảo)?|chunk_ids?|căn\s+cứ)|[\s\-+*•:,;.\"'()\[\]]", re.IGNORECASE)


def strip_chunk_ids(reply: str) -> str:
    """Take chunk_ids out of the answer ("(chunk_id: 254_...:5:2)", a line "Nguồn: ..."): they belong in sources,
    and their digits would be flagged as unsourced numbers. A line left with nothing else goes."""
    if not re.search(_CHUNK_ID, reply):
        return reply
    lines = []
    for line in reply.split("\n"):
        if re.search(_CHUNK_ID, line) or re.search(r"chunk_ids?", line, re.IGNORECASE):
            line = _EMPTY_BRACKETS.sub("", _CHUNK_REF.sub("", line))
            if not _LEFTOVER.sub("", line):  # "Nguồn tham khảo (chunk_id):", a bare list of ids
                continue
        lines.append(line)
    return "\n".join(lines)


def add_sources(reply: str, sources: list[str], hits: list[dict]) -> str:
    """Append "Căn cứ: ..." built by code from the sources that search_rules really returned; others are dropped."""
    by_id = {h.get("chunk_id"): h for h in hits}
    labels = list(dict.fromkeys(cite_label(by_id[c]) for c in sources if c in by_id))
    return f"{reply}\nCăn cứ: {'; '.join(labels)}." if labels else reply


def check_reply(reply: str, tool_outputs: list[str], rules_called: bool) -> tuple[str, str | None]:
    """Append a warning (never rewrite) when an amount is not in any tool result, or rules are not cited."""
    sourced, ids = set(), set()
    for out in tool_outputs:
        try:
            _collect(json.loads(out), sourced, ids)
        except ValueError:
            sourced |= {_digits(t) for t in _NUMBER_RE.findall(out)}
    warnings, outcome = [], None
    for num, unit in _SCALED_RE.findall(reply):
        value = round(float(num.replace(",", ".")) * _SCALE[unit.lower()])
        if not any(abs(value - int(s)) <= _SCALE[unit.lower()] // 100 for s in sourced):  # "1,25 triệu" ~ 1.250.000
            warnings.append(f"⚠ Số liệu {num} {unit} không có trong kết quả tra sổ, hãy kiểm lại.")
            outcome = outcome or "warn:UNSOURCED_NUMBER"
    for token in _NUMBER_RE.findall(reply):
        digits = _digits(token)
        if len(digits) == 4 and 1900 <= int(digits) <= 2100 and token == digits:
            continue  # a year
        if token == digits and digits.lstrip("0") in ids:
            continue  # an invoice number written as is, not an amount
        if digits not in sourced:
            warnings.append(f"⚠ Số liệu {token} không có trong kết quả tra sổ, hãy kiểm lại.")
            outcome = outcome or "warn:UNSOURCED_NUMBER"
    hits = _rule_hits(tool_outputs) if rules_called else []
    if hits:
        folded = reply.lower()

        def cited(h: dict) -> bool:
            doc = re.search(r"\d+/\d{4}", h["van_ban"])
            return h["dieu"].lower() in folded and (doc is None or doc.group() in folded)

        if not any(cited(h) for h in hits):
            warnings.append("⚠ Câu trả lời chưa trích Điều/Khoản.")
            outcome = outcome or "warn:NO_CITATION"
    return (reply + "\n" + "\n".join(warnings) if warnings else reply), outcome


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


def _blocks(content) -> list[str]:
    """Tool output as separate texts: an MCP tool returning a list sends one JSON text block per item."""
    if isinstance(content, str):
        return [content]
    return [b.get("text", "") if isinstance(b, dict) else str(b) for b in content]


def _message(question: str, periods: list[DateRange]) -> str:
    lines = [f"- {fence(p.text)}: {p.date_from} đến {p.date_to}" for p in periods] or ["(không có: tính trên toàn bộ sổ)"]
    return "<periods>\n" + "\n".join(lines) + "\n</periods>\n<question>\n" + fence(question) + "\n</question>"


class AgentQA:
    """Real qa_agent. tools: read-only tools only (qa_tools + search_rules)."""

    def __init__(self, model, tools: list, max_model_calls: int = MAX_MODEL_CALLS):
        self.max_model_calls = max_model_calls
        self.tool_names = [t.name for t in tools]
        self.rules = next((t for t in tools if t.name == "search_rules"), None)
        # The answer ends with a forced TraLoi call: the model names its sources, code writes the citation line.
        self.agent = create_agent(model, tools, system_prompt=PROMPT, middleware=[
            ModelCallLimitMiddleware(run_limit=max_model_calls, exit_behavior="error")],
            response_format=ToolStrategy(TraLoi, tool_message_content="Đã gửi câu trả lời."))

    async def _rules_first(self, question: str, config: dict | None) -> list:
        """search_rules on the question as asked, shown to the agent as its own first call: its own queries keep one
        part of a two-part question and miss more articles (E1 on the question 100% vs 94% for type a)."""
        call = {"type": "tool_call", "id": "rules_first", "name": "search_rules", "args": {"query": question}}
        return [AIMessage(content="", tool_calls=[call]), await self.rules.ainvoke(call, config=config)]

    async def answer(self, question: str, periods: list[DateRange], config: dict | None = None,
                     rules_first: bool = False) -> QAResult:
        try:
            seed = await self._rules_first(question, config) if rules_first and self.rules else []
            out = await self.agent.ainvoke({"messages": [HumanMessage(_message(question, periods)), *seed]},
                                           config=config)
        except ModelCallLimitExceededError:
            return QAResult(reply=f"Chưa trả lời được câu này (agent dừng sau {self.max_model_calls} bước). Thử hỏi gọn hơn.",
                            outcome="error:QA_LIMIT")
        except (openai.APIError, httpx.HTTPError, TimeoutError, ConnectionError):
            return QAResult(reply="Chưa trả lời được câu này (LLM không phản hồi). Thử hỏi gọn hơn.",
                            outcome="error:LLM_UNAVAILABLE")
        msgs = out["messages"]
        tool_msgs = [m for m in msgs if isinstance(m, ToolMessage) and m.name in self.tool_names]  # not TraLoi
        used = list(dict.fromkeys(m.name for m in tool_msgs))
        structured = out.get("structured_response")
        final = next((m for m in reversed(msgs) if isinstance(m, AIMessage)), None)
        text = strip_chunk_ids(structured.answer if structured else (_text(final.content) if final else ""))
        sources = list(structured.sources) if structured else []
        all_hits = _rule_hits([b for m in tool_msgs if m.name == "search_rules" for b in _blocks(m.content)])
        reply, outcome = check_reply(add_sources(text, sources, all_hits),
                                     [b for m in tool_msgs for b in _blocks(m.content)],
                                     rules_called="search_rules" in used)
        if not used:
            reply, outcome = reply + "\n⚠ Trả lời không dựa trên tra sổ hay quy định, hãy kiểm lại.", outcome or "warn:NO_TOOL"
        queries = [c["args"].get("query", "") for m in msgs if isinstance(m, AIMessage) for c in m.tool_calls
                   if c["name"] == "search_rules"]
        hits = [{k: h.get(k) for k in ("van_ban", "dieu", "khoan", "chunk_id")} for h in all_hits]
        return QAResult(reply=reply, tools_used=used, outcome=outcome, rule_queries=queries, rule_hits=hits,
                        rule_sources=sources)
