"""
Microsoft Agent Framework (MAF) flavor of orchestration/graph.py.

Reuses all existing domain nodes untouched:
  supervisor_node -> parallel_workers_node -> synthesizer_node

Provides a compiled app wrapper with .invoke(state, config=...) matching
the existing LangGraph StateGraph interface used by api.py.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from contextvars import copy_context
import time
from typing import Any, Dict, Optional

from langchain_core.messages import HumanMessage

try:
    from agent_framework import (
        Executor,
        WorkflowBuilder,
        WorkflowContext,
        handler,
    )
except ImportError as exc:
    raise ImportError(
        "Microsoft Agent Framework is not installed in this .venv. "
        "Run: pip install agent-framework --pre"
    ) from exc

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


# ---------------------------------------------------------------------------
# Shared parallel worker logic (exact parity with LangGraph version)
# ---------------------------------------------------------------------------
def _merge_state(base: AMAState, update: Optional[Dict[str, Any]]) -> AMAState:
    if not update:
        return base
    merged = dict(base)
    merged.update(update)
    return merged  # type: ignore[return-value]


def _run_worker_timed(name: str, fn: Any, state: AMAState) -> dict:
    t0 = time.perf_counter()
    print(f"[MAF] worker '{name}' START", flush=True)
    res = fn(state)
    print(f"[MAF] worker '{name}' END in {time.perf_counter() - t0:.2f}s", flush=True)
    return res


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
            name: pool.submit(copy_context().run, _run_worker_timed, name, WORKER_MAP[name], state)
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

    # Deterministic completeness check: retry once in parallel with an explicit nudge
    user_prompt = next(
        (m.content for m in reversed(state.get("messages", [])) if getattr(m, "type", "") == "human"),
        "",
    ).lower()

    has_hotel = any(p.get("type") == "hotel" for p in pending)
    has_transport = any(p.get("type") == "transport" for p in pending)

    needs_hotel = any(k in user_prompt for k in ("hotel", "stay", "room", "night", "resort"))
    needs_transport = any(k in user_prompt for k in ("flight", "taxi", "cab", "train", "bus", "fly", "round-trip"))

    retry_specs = []
    if needs_hotel and not has_hotel:
        retry_specs.append((
            "hospitality",
            "MANDATORY RETRY: No hotel booking proposal was created yet. "
            "Call `book_hotel` now for each city stay in the user's request.",
        ))
    if needs_transport and not has_transport:
        retry_specs.append((
            "leisure",
            "MANDATORY RETRY: No transport booking proposals were created yet. "
            "Call `book_transport` now for EVERY requested leg (e.g., Pune→Mumbai taxi, "
            "Mumbai→Udaipur round-trip flight).",
        ))

    if retry_specs:
        print(f"[MAF retry] Retrying {[n for n, _ in retry_specs]} in parallel", flush=True)
        with ThreadPoolExecutor(max_workers=len(retry_specs)) as retry_pool:
            retry_futures = {}
            for name, nudge in retry_specs:
                retry_state = dict(state)
                retry_state["messages"] = list(state.get("messages", [])) + [HumanMessage(content=nudge)]
                retry_futures[name] = retry_pool.submit(
                    copy_context().run,
                    _run_worker_timed,
                    f"{name}_retry",
                    WORKER_MAP[name],
                    retry_state,  # type: ignore[arg-type]
                )
            for name, fut in retry_futures.items():
                try:
                    res = fut.result(timeout=WORKER_TIMEOUT_SECONDS)
                    notes.update(res.get("domain_notes", {}))
                    trace.extend(res.get("trace", [])[base_trace_len:])
                    added = 0
                    for item in res.get("pending_bookings", []):
                        ref = item.get("booking_ref")
                        if ref and ref not in seen_refs:
                            pending.append(item)
                            seen_refs.add(ref)
                            added += 1
                    print(f"[MAF retry] {name} added {added} new booking proposal(s)", flush=True)
                except Exception as exc:
                    print(f"[MAF retry] {name} FAILED: {type(exc).__name__}: {exc}", flush=True)
                    trace.append({
                        "node": f"{name}_retry",
                        "provider": "error",
                        "detail": f"RETRY FAILED: {type(exc).__name__}: {exc}",
                    })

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


# ---------------------------------------------------------------------------
# Microsoft Agent Framework Executors
# ---------------------------------------------------------------------------
class SupervisorExecutor(Executor):
    def __init__(self) -> None:
        super().__init__(id="supervisor")

    @handler
    async def handle(self, state: dict, ctx: WorkflowContext[dict]) -> None:
        t0 = time.perf_counter()
        update = supervisor_node(state)  # type: ignore[arg-type]
        print(f"[MAF] supervisor END in {time.perf_counter() - t0:.2f}s (agents={update.get('agents_to_call')})", flush=True)
        await ctx.send_message(_merge_state(state, update))  # type: ignore[arg-type]


class ParallelWorkersExecutor(Executor):
    def __init__(self) -> None:
        super().__init__(id="workers")

    @handler
    async def handle(self, state: dict, ctx: WorkflowContext[dict]) -> None:
        t0 = time.perf_counter()
        update = parallel_workers_node(state)  # type: ignore[arg-type]
        print(f"[MAF] parallel_workers END in {time.perf_counter() - t0:.2f}s", flush=True)
        await ctx.send_message(_merge_state(state, update))  # type: ignore[arg-type]


class SynthesizerExecutor(Executor):
    def __init__(self) -> None:
        super().__init__(id="synthesizer")

    @handler
    async def handle(self, state: dict, ctx: WorkflowContext[None, dict]) -> None:
        t0 = time.perf_counter()
        update = synthesizer_node(state)  # type: ignore[arg-type]
        print(f"[MAF] synthesizer END in {time.perf_counter() - t0:.2f}s", flush=True)
        await ctx.yield_output(_merge_state(state, update))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Drop-in wrapper matching LangGraph's compiled app (.invoke / MemorySaver)
# ---------------------------------------------------------------------------
class MAFCompiledApp:
    """Thin adapter exposing LangGraph-compatible .invoke(state, config=...) over a MAF Workflow."""

    def __init__(self, workflow: Any) -> None:
        self._workflow = workflow
        self._checkpoints: Dict[str, AMAState] = {}

    async def ainvoke(self, state: AMAState, config: Optional[Dict[str, Any]] = None) -> AMAState:
        thread_id = (config or {}).get("configurable", {}).get("thread_id")
        events = await self._workflow.run(state)
        outputs = events.get_outputs()
        final_state: AMAState = outputs[-1] if outputs else state

        if thread_id:
            self._checkpoints[thread_id] = final_state
        return final_state

    def invoke(self, state: AMAState, config: Optional[Dict[str, Any]] = None) -> AMAState:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.ainvoke(state, config=config))

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self.ainvoke(state, config=config)).result()

    def get_state(self, config: Optional[Dict[str, Any]] = None) -> Optional[AMAState]:
        thread_id = (config or {}).get("configurable", {}).get("thread_id")
        if not thread_id:
            return None
        return self._checkpoints.get(thread_id)


def build_app() -> MAFCompiledApp:
    """Drop-in replacement for LangGraph's build_app()."""
    supervisor = SupervisorExecutor()
    workers = ParallelWorkersExecutor()
    synthesizer = SynthesizerExecutor()

    workflow = (
        WorkflowBuilder(start_executor=supervisor)
        .add_edge(supervisor, workers)
        .add_edge(workers, synthesizer)
        .build()
    )
    return MAFCompiledApp(workflow)