from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from contextvars import copy_context
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from core.state import AMAState
from agents.supervisor import supervisor_node
from agents.finance_agent import finance_node
from agents.leisure_agent import leisure_node
from agents.hospitality_agent import hospitality_node
from agents.synthesizer import synthesizer_node

WORKER_MAP = {
    "finance": finance_node,
    "leisure": leisure_node,
    "hospitality": hospitality_node,
}

WORKER_TIMEOUT_SECONDS = 120


def parallel_workers_node(state: AMAState) -> dict:
    selected = [a for a in state.get("agents_to_call", []) if a in WORKER_MAP]
    if not selected:
        return {}

    notes = dict(state.get("domain_notes", {}))
    trace = list(state.get("trace", []))
    base_trace_len = len(trace)

    pending = list(state.get("pending_bookings", []))
    seen_refs = {p.get("booking_ref") for p in pending if p.get("booking_ref")}

    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        futures = {
            name: pool.submit(copy_context().run, WORKER_MAP[name], state)
            for name in selected
        }
        for name, fut in futures.items():
            try:
                res = fut.result(timeout=WORKER_TIMEOUT_SECONDS)
            except FuturesTimeoutError:
                trace.append({
                    "node": name,
                    "provider": "timeout",
                    "detail": f"TIMEOUT after {WORKER_TIMEOUT_SECONDS}s",
                })
                notes[name] = f"Worker '{name}' timed out after {WORKER_TIMEOUT_SECONDS}s."
                continue
            except Exception as exc:
                trace.append({
                    "node": name,
                    "provider": "error",
                    "detail": f"FAILED: {type(exc).__name__}: {exc}",
                })
                notes[name] = f"Worker '{name}' failed: {exc}"
                continue

            notes.update(res.get("domain_notes", {}))
            trace.extend(res.get("trace", [])[base_trace_len:])

            for item in res.get("pending_bookings", []):
                ref = item.get("booking_ref")
                if ref and ref not in seen_refs:
                    pending.append(item)
                    seen_refs.add(ref)

    if pending:
        lines = []
        for p in pending:
            ref = p.get("booking_ref", "UNKNOWN")
            p_type = p.get("type", "booking")
            total = p.get("total_fare_inr") or p.get("total_cost_inr") or 0
            if p_type == "transport":
                label = f"{p.get('operator', '')} ({p.get('origin', '')} → {p.get('destination', '')})"
            elif p_type == "hotel":
                label = f"{p.get('hotel_name', '')} ({p.get('city', '')}, {p.get('nights', 1)}N, {p.get('rooms', 1)} rm)"
            else:
                label = p_type.title()
            lines.append(f"- `{ref}` [{p_type.upper()}]: {label} — ₹{int(total):,} (PENDING_HITL_APPROVAL)")
        notes["hitl_pending_summary"] = (
            "The following booking proposals have ALREADY been queued by upstream worker nodes "
            "for Human-in-the-Loop approval. Do NOT say 'no booking tools are available' or "
            "'nothing has been submitted'. Summarize them as pending human approval:\n"
            + "\n".join(lines)
        )

    return {
        "domain_notes": notes,
        "pending_bookings": pending,
        "trace": trace,
        "step_count": state.get("step_count", 0) + len(selected),
    }


def build_app():
    g = StateGraph(AMAState)
    g.add_node("supervisor", supervisor_node)
    g.add_node("workers", parallel_workers_node)
    g.add_node("synthesizer", synthesizer_node)

    g.set_entry_point("supervisor")
    g.add_edge("supervisor", "workers")
    g.add_edge("workers", "synthesizer")
    g.add_edge("synthesizer", END)

    return g.compile(checkpointer=MemorySaver())