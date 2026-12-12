"""LLM endpoint smoke check (Phase 0 gate 2A).

Verifies the configured OpenAI-compatible endpoint supports:
1) tool calling
2) structured output

Exits 0 only when both checks pass. Prints the endpoint-returned model name.
Uses synthetic prompts only. Do NOT send real invoice data.
"""

from __future__ import annotations

import os
import sys
from typing import Literal

from dotenv import load_dotenv
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field


REQUIRED_ENV_VARS = ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")


class IntentProbe(BaseModel):
    """Synthetic schema for structured-output check."""

    intent: Literal["ghi_so", "hoi_dap"] = Field(
        description="Intent label for a synthetic accounting-assistant message."
    )
    confidence: float = Field(description="Confidence score between 0 and 1.")


@tool
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


def _missing_env_vars() -> list[str]:
    return [name for name in REQUIRED_ENV_VARS if not os.environ.get(name)]


def _require_env() -> tuple[str, str, str]:
    missing = _missing_env_vars()
    if missing:
        print("ERROR: Missing required environment variables for LLM check:", file=sys.stderr)
        for name in missing:
            print(f"  - {name}", file=sys.stderr)
        print(
            "Set OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL in .env or the environment.",
            file=sys.stderr,
        )
        sys.exit(1)
    return (
        os.environ["OPENAI_BASE_URL"],
        os.environ["OPENAI_API_KEY"],
        os.environ["OPENAI_MODEL"],
    )


def _extract_model_name(response) -> str | None:
    metadata = getattr(response, "response_metadata", None) or {}
    for key in ("model_name", "model", "model_id"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value
    # Some providers nest model info differently; fall back to None.
    return None


def check_tool_calling(llm: ChatOpenAI) -> tuple[bool, str, str | None]:
    """Check 1: model must emit a tool call for add(a,b)."""
    llm_with_tools = llm.bind_tools([add])
    response = llm_with_tools.invoke(
        "Use the add tool to add 2 and 3. You must call the tool."
    )
    tool_calls = getattr(response, "tool_calls", None) or []
    model_name = _extract_model_name(response)

    if not tool_calls:
        return False, "tool-calling check FAILED: model did not emit any tool call", model_name

    first = tool_calls[0]
    name = first.get("name")
    args = first.get("args")
    if name != "add":
        return False, f"tool-calling check FAILED: expected tool 'add', got {name!r}", model_name
    if not isinstance(args, dict) or "a" not in args or "b" not in args:
        return (
            False,
            f"tool-calling check FAILED: tool call args missing/invalid: {args!r}",
            model_name,
        )

    return True, f"tool-calling check PASS (tool={name}, args={args})", model_name


def check_structured_output(llm: ChatOpenAI) -> tuple[bool, str]:
    """Check 2: model must return validated structured output."""
    # Use function_calling because tool-calling is already a Phase 0 gate and
    # is the most compatible structured-output path across OpenAI-compatible endpoints.
    structured_llm = llm.with_structured_output(IntentProbe, method="function_calling")
    result = structured_llm.invoke(
        "Classify this synthetic message: 'Toi muon ghi so hoa don mua hang hom nay.' "
        "Return intent='ghi_so' or 'hoi_dap' and a confidence between 0 and 1."
    )

    if not isinstance(result, IntentProbe):
        # Some implementations may return dict; validate explicitly.
        try:
            result = IntentProbe.model_validate(result)
        except Exception as exc:
            return False, f"structured-output check FAILED: invalid result {result!r} ({exc})"

    if result.intent not in ("ghi_so", "hoi_dap"):
        return False, f"structured-output check FAILED: invalid intent {result.intent!r}"
    confidence = result.confidence
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return False, f"structured-output check FAILED: invalid confidence {confidence!r}"
    if not (0 <= float(confidence) <= 1):
        return False, f"structured-output check FAILED: confidence out of range {confidence!r}"

    return (
        True,
        f"structured-output check PASS (intent={result.intent}, confidence={result.confidence})",
    )


def main() -> None:
    load_dotenv()
    base_url, api_key, model = _require_env()

    llm = ChatOpenAI(
        base_url=base_url,
        api_key=api_key,
        model=model,
        temperature=0,
    )

    try:
        tool_ok, tool_msg, model_name = check_tool_calling(llm)
    except Exception as exc:
        print(f"tool-calling check: FAIL ({exc})", file=sys.stderr)
        sys.exit(1)
    print(tool_msg)

    try:
        structured_ok, structured_msg = check_structured_output(llm)
    except Exception as exc:
        print(f"structured-output check: FAIL ({exc})", file=sys.stderr)
        sys.exit(1)
    print(structured_msg)

    if model_name:
        print(f"model_name={model_name}")
    else:
        print("model_name=UNKNOWN")
        print("ERROR: endpoint did not return model name in response metadata", file=sys.stderr)
        sys.exit(1)

    if tool_ok and structured_ok:
        print("LLM endpoint check: PASS")
        sys.exit(0)

    print("LLM endpoint check: FAIL", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
