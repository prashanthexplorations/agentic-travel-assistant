from langchain_core.messages import AIMessage, SystemMessage
from core.llm_factory import get_llm, detect_provider
from core.state import AMAState


def synthesizer_node(state: AMAState) -> dict:
    # Use Gemini Flash first for fast pure-text synthesis (falls back to Azure gpt-6-luna)
    llm = get_llm(prefer="gemini", timeout=25)

    notes_summary = "\n\n".join(
        f"[{k.upper()}]\n{v}" for k, v in state.get("domain_notes", {}).items()
    )
    prompt = (
        "Synthesize a clear, scannable, executive final response strictly from the specialist "
        "findings below. Keep it concise (under 350 words), use short bullets and at most one "
        "compact 2–3 column budget table, and surface all booking_ref IDs, ServiceNow RITM "
        "tickets, FX/tax notes, and HITL pending-approval status. Do not invent data or add fluff.\n\n"
        f"{notes_summary}"
    )

    # Pass only the latest human message instead of the full conversation history
    latest_user_msg = next(
        (m for m in reversed(state.get("messages", [])) if getattr(m, "type", "") == "human"),
        None,
    )
    messages = [SystemMessage(content=prompt)]
    if latest_user_msg:
        messages.append(latest_user_msg)

    resp = llm.invoke(messages)
    final_text = getattr(resp, "text", None) or str(resp.content)

    trace = list(state.get("trace", [])) + [
        {
            "node": "synthesizer",
            "provider": detect_provider(resp),
            "detail": "Generated final unified response",
        }
    ]
    return {"messages": [AIMessage(content=final_text)], "trace": trace}