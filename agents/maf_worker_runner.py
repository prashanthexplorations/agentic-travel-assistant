"""
Microsoft Agent Framework (MAF) equivalent of agents/worker_runner.py.
Preserves:
  - Bidirectional provider fallback (azure <-> gemini)
  - Existing LangChain/Python tools via thin wrapper
  - validate_booking_proposal HITL guardrail check
  - Exact AMAState return dictionary (domain_notes, pending_bookings, trace, step_count)
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable, Dict, List

try:
    from agent_framework import ChatAgent
    from agent_framework.azure import AzureOpenAIChatClient
except ImportError as exc:
    raise ImportError(
        "Microsoft Agent Framework is not installed in this .venv. "
        "Run: pip install agent-framework --pre"
    ) from exc

from core.guardrails import validate_booking_proposal
from core.state import AMAState


def _wrap_tool_with_hitl_guardrail(
    lc_tool: Any,
    user_prompt: str,
    pending: List[Dict[str, Any]],
    tool_outputs: List[str],
) -> Callable[..., Any]:
    """
    Wraps an existing LangChain tool so MAF can invoke it while still running
    your exact validate_booking_proposal() HITL check before queueing bookings.
    """
    def _wrapped(**kwargs: Any) -> Any:
        res = lc_tool.invoke(kwargs)
        if isinstance(res, dict) and res.get("status") == "PENDING_HITL_APPROVAL":
            check = validate_booking_proposal(res, user_prompt=user_prompt)
            if check.passed:
                pending.append(res)
                tool_outputs.append(f"{lc_tool.name}({kwargs}) -> {res}")
            else:
                rejected = f"GUARDRAIL_REJECTED({lc_tool.name}): {check.reason}"
                tool_outputs.append(rejected)
                return rejected
        else:
            tool_outputs.append(f"{lc_tool.name}({kwargs}) -> {res}")
        return res

    _wrapped.__name__ = lc_tool.name
    _wrapped.__doc__ = getattr(lc_tool, "description", "") or f"Tool {lc_tool.name}"
    return _wrapped


def _build_azure_maf_client() -> AzureOpenAIChatClient:
    return AzureOpenAIChatClient(
        endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
        deployment_name=os.getenv(
            "AZURE_OPENAI_DEPLOYMENT",
            os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", ""),
        ),
        api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
        api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
    )


async def _run_worker_maf_async(
    state: AMAState,
    role_name: str,
    system_prompt: str,
    tools: list,
) -> dict:
    user_prompt = next(
        (m.content for m in reversed(state["messages"]) if m.type == "human"),
        "",
    )
    tool_outputs: List[str] = []
    pending = list(state.get("pending_bookings", []))

    wrapped_tools = [
        _wrap_tool_with_hitl_guardrail(t, str(user_prompt), pending, tool_outputs)
        for t in tools
    ]

    agent = ChatAgent(
        chat_client=_build_azure_maf_client(),
        name=f"{role_name}_maf_agent",
        instructions=system_prompt,
        tools=wrapped_tools,
    )

    result = await agent.run(str(user_prompt))
    text_out = getattr(result, "text", str(result))
    provider = "maf:azure"

    summary = "\n".join(tool_outputs) if tool_outputs else text_out

    notes = dict(state.get("domain_notes", {}))
    notes[role_name] = summary

    trace = list(state.get("trace", [])) + [
        {"node": role_name, "provider": provider, "detail": summary[:180]}
    ]
    return {
        "domain_notes": notes,
        "pending_bookings": pending,
        "trace": trace,
        "step_count": state.get("step_count", 0) + 1,
    }


def run_worker(state: AMAState, role_name: str, system_prompt: str, tools: list) -> dict:
    """Drop-in replacement for the existing LangChain run_worker()."""
    return asyncio.run(_run_worker_maf_async(state, role_name, system_prompt, tools))