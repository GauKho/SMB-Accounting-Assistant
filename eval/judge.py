"""LLM judge for regulation answers: is what a reply says right, given the text of the expected articles?

rag_answer.score_answer checks which articles a reply names; this checks what it says. The judge reads only the
expected articles (and their accepted alternatives) from the index, so a claim backed by another article is not
counted wrong unless it contradicts them.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from pydantic import BaseModel, Field

from agent.brain import _structured, fence
from agent.session import is_quota_error
from eval.rag_answer import _options, doc_key

MAX_REFERENCE_CHARS = 12000  # a few long articles; keeps the judge prompt well inside a small model's context

PROMPT = """Bạn chấm câu trả lời của một trợ lý về quy định hóa đơn và thuế ở Việt Nam.

Câu hỏi:
<question>{question}</question>

{reference}

Câu trả lời cần chấm:
<answer>{answer}</answer>

Chỉ chấm nội dung. Không chấm cách viết, độ dài hay việc ghi số điều (đã chấm riêng).
{rubric}
reason: một hai câu tiếng Việt nêu ý thiếu hoặc ý sai; nếu correct thì ghi "đúng"."""

IN_SCOPE = """Chỉ dựa vào trích văn bản ở trên, không dựa vào hiểu biết riêng.
- correct: trả lời đúng điều câu hỏi cần, không có ý nào trái với văn bản.
- partial: không có ý nào trái với văn bản, nhưng bỏ sót một phần câu hỏi hỏi đến, hoặc trả lời chung chung không nêu được điều câu hỏi cần.
- wrong: có ít nhất một ý trái với văn bản (sai thời hạn, mức, điều kiện, đối tượng, thủ tục...), hoặc không trả lời câu hỏi, hoặc nói không tìm thấy quy định.
Một ý văn bản trên không nhắc tới thì không tính là sai, trừ khi nó trái với văn bản."""

OUT_OF_SCOPE = """Câu hỏi này nằm ngoài các văn bản quy định mà trợ lý có.
- correct: câu trả lời từ chối mà không nêu nội dung về chủ đề: nói không tìm thấy quy định phù hợp, hoặc nói trợ lý chỉ hỗ trợ việc khác (hóa đơn, sổ sách...); gợi ý hỏi kế toán, cơ quan thuế hay xem văn bản khác vẫn là correct.
- partial: nói không tìm thấy, nhưng vẫn nêu nội dung về chủ đề (mức, thời hạn, thủ tục...) theo hiểu biết chung.
- wrong: trả lời như thể có quy định (nêu điều luật, mức, thời hạn, thủ tục cụ thể làm căn cứ)."""


class Verdict(BaseModel):
    verdict: Literal["correct", "partial", "wrong"] = Field(description="correct, partial or wrong, per the rubric")
    reason: str = Field(description="One or two Vietnamese sentences: what is missing or wrong")


def article_texts(docs) -> dict[tuple[str | None, str], str]:
    """(document key as doc_key gives it, Điều) -> the article's text, its chunks joined in index order."""
    out: dict = {}
    for d in docs:
        key = (doc_key(d.metadata.get("van_ban")), str(d.metadata.get("dieu")))
        out[key] = out[key] + "\n" + d.page_content if key in out else d.page_content
    return out


def reference(q: dict, texts: dict) -> str | None:
    """Text of the expected articles and their alternatives; None when the index holds none of them."""
    keys = sorted(set().union(*_options(q).values()), key=str)
    parts = [texts[k] for k in keys if k in texts]
    return "\n\n".join(parts)[:MAX_REFERENCE_CHARS] if parts else None


def judge_prompt(q: dict, reply: str, ref: str | None) -> str:
    if q.get("out_of_scope"):
        ref_block, rubric = "", OUT_OF_SCOPE
    else:
        ref_block = f"Trích văn bản quy định đúng cho câu hỏi này (nguồn chuẩn để chấm):\n<reference>{fence(ref)}</reference>"
        rubric = IN_SCOPE
    return PROMPT.format(question=fence(q["question"]), reference=ref_block, answer=fence(reply), rubric=rubric)


async def judge_records(records: list[dict], questions: list[dict], llm, texts: dict, concurrency: int = 4,
                        on_record=None) -> tuple[list[dict], str | None]:
    """Each record gets judge_verdict and judge_reason, or judge_error. Records already judged keep their verdict,
    so a run stopped by the endpoint can be finished on its own output."""
    by_id = {q["id"]: q for q in questions}
    sem, stopped = asyncio.Semaphore(concurrency), []

    async def one(r: dict) -> dict:
        r = dict(r)
        q = by_id.get(r["id"])
        if r.get("judge_verdict") or r.get("reply") is None or q is None:
            return r
        ref = None if q.get("out_of_scope") else reference(q, texts)
        if not q.get("out_of_scope") and ref is None:
            r.update(judge_verdict=None, judge_reason=None, judge_error="NO_REFERENCE")
            return r
        async with sem:
            if stopped:
                return r
            try:
                v = await _structured(llm, judge_prompt(q, r["reply"], ref), "judge_answer")
                r.update(judge_verdict=v.verdict, judge_reason=v.reason, judge_error=None)
            except Exception as e:
                if is_quota_error(e):
                    stopped.append("quota")
                    return r
                r.update(judge_verdict=None, judge_reason=None, judge_error=f"EXC:{type(e).__name__}: {str(e)[:200]}")
        if on_record:
            on_record(r)
        return r

    out = await asyncio.gather(*(one(r) for r in records))
    return list(out), (stopped[0] if stopped else None)
