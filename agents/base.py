from langchain_core.messages import SystemMessage, ToolMessage
from core.llm_factory import get_tool_llm, detect_provider
from core.state import AMAState
from core.guardrails import validate_booking_proposal


def run_worker(state: AMAState, role_name: str, system_prompt: str, tools: list) -> dict:
    # Prefer Azure OpenAI for reliable multi-tool calling; keep Gemini as fallback
    prefer = "azure" if role_name in {"leisure", "hospitality"} else "azure"
    fallback = "gemini" if prefer == "azure" else "azure"
    primary_llm = get_tool_llm(tools, prefer=prefer)
    fallback_llm = get_tool_llm(tools, prefer=fallback)
    tool_map = {t.name: t for t in tools}

    messages = [SystemMessage(content=system_prompt)] + list(state["messages"])
    user_prompt = next(
        (m.content for m in reversed(state["messages"]) if m.type == "human"),
        "",
    )

    tool_outputs = []
    pending = list(state.get("pending_bookings", []))
    provider = "unknown"
    text_out = ""
    fallback_note = ""

    # Allow up to 5 rounds so a worker can search first, then call book_* for every leg/stay
    for round_idx in range(5):
        try:
            ai_msg = primary_llm.invoke(messages)
        except Exception as exc:
            fallback_note = f" [fallback from {prefer}: {type(exc).__name__}]"
            print(f"[{role_name}] Primary ({prefer}) failed: {exc}", flush=True)
            ai_msg = fallback_llm.invoke(messages)

        provider = detect_provider(ai_msg) + fallback_note
        tool_calls = getattr(ai_msg, "tool_calls", None)
        if not tool_calls:
            print(
                f"[{role_name}] Stopped with NO tool calls on round {round_idx + 1} "
                f"(text={str(ai_msg.content)[:120]!r})",
                flush=True,
            )
            text_out = getattr(ai_msg, "text", None) or str(ai_msg.content)
            break

        # Append AIMessage only when we are actually going to execute tool calls
        messages.append(ai_msg)
        added_tool_msg = False

        for tc in tool_calls:
            fn = tool_map.get(tc["name"])
            if fn:
                res = fn.invoke(tc["args"])
                if isinstance(res, dict) and res.get("status") == "PENDING_HITL_APPROVAL":
                    check = validate_booking_proposal(res, user_prompt=str(user_prompt))
                    if check.passed:
                        pending.append(res)
                        tool_outputs.append(f"{tc['name']}({tc['args']}) -> {res}")
                    else:
                        print(
                            f"[{role_name}] GUARDRAIL_REJECTED {tc['name']}: {check.reason}",
                            flush=True,
                        )
                        tool_outputs.append(f"GUARDRAIL_REJECTED({tc['name']}): {check.reason}")
                else:
                    tool_outputs.append(f"{tc['name']}({tc['args']}) -> {res}")

                messages.append(ToolMessage(content=str(res), tool_call_id=tc["id"]))
                added_tool_msg = True

        # Prevent trailing AIMessage without a ToolMessage (fixes Gemini prefilling error)
        if not added_tool_msg:
            break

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