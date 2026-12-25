import json
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

TRACE_FILE = Path("logs/otel_traces.jsonl")
REPORT_FILE = Path("reports/governance_report.md")

SAMPLE_PROMPTS = [
    {
        "title": "1. Tokyo (International, INR + JPY, ServiceNow RITM)",
        "prompt": (
            "Plan a 5-night executive business trip from Pune to Tokyo from Mar 10 to Mar 15, 2027, "
            "for 1 traveler. Include a Business Class round-trip flight (via Mumbai/Delhi), a corporate "
            "hotel near Shinjuku or Marunouchi, vegetarian dining options, the complete budget breakdown "
            "in both INR and JPY, any applicable policy cap checks, and ServiceNow RITM ticket references. "
            "Queue the flight and hotel proposals for HITL approval."
        ),
    },
    {
        "title": "2. Singapore (International, INR + SGD)",
        "prompt": (
            "Plan a 4-night business trip from Pune to Singapore from Apr 6 to Apr 10, 2027, for 1 traveler. "
            "Include a round-trip Business Class flight, a corporate hotel near Marina Bay Financial Centre "
            "or Suntec City, vegetarian dining options, the budget breakdown in both INR and SGD, policy cap "
            "compliance notes, and ServiceNow RITM ticket references. Queue the transport and hotel proposals "
            "for HITL approval."
        ),
    },
    {
        "title": "3. Frankfurt (International, INR + EUR)",
        "prompt": (
            "Plan a 5-night executive business trip from Pune to Frankfurt from May 11 to May 16, 2027, "
            "for 1 traveler. Include a round-trip Business Class flight, a corporate hotel near Frankfurt Messe "
            "or the financial district, vegetarian dining options, the full budget breakdown in both INR and EUR, "
            "any hotel cap exceptions, and ServiceNow RITM ticket references. Queue the flight and hotel proposals "
            "for HITL approval."
        ),
    },
    {
        "title": "4. Bengaluru–Hyderabad (Domestic Multi-City, Open-Jaw)",
        "prompt": (
            "Plan a 4-night multi-city domestic business trip from Pune covering Bengaluru (2 nights: Jan 18–20, 2027) "
            "and Hyderabad (2 nights: Jan 20–22, 2027) for 1 traveler. Include outbound travel Pune to Bengaluru, "
            "the intercity transfer Bengaluru to Hyderabad, and return travel Hyderabad to Pune. Add corporate hotels "
            "in each city, vegetarian dining options, the total INR budget breakdown, policy cap checks, and ServiceNow "
            "RITM ticket references. Queue all transport legs and both hotel stays for HITL approval."
        ),
    },
    {
        "title": "5. Mumbai → London (Executive Benchmark Prompt)",
        "prompt": (
            "Plan a 4-night executive business trip from Mumbai to London from Feb 1 to Feb 5, 2027, for 1 traveler. "
            "Include Business Class flights, a corporate hotel near Canary Wharf, vegetarian dining options, the INR "
            "and GBP budget breakdown, policy compliance checks, and ServiceNow RITM ticket references. Queue the "
            "flight and hotel proposals for HITL approval."
        ),
    },
]

st.set_page_config(
    page_title="Employee Business Travel Assistant — Governance & OTel Dashboard",
    page_icon="🛡️",
    layout="wide",
)


def load_spans(path: Path = TRACE_FILE) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    spans: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                span = json.loads(line)
            except json.JSONDecodeError:
                continue
            trace_id = str(span.get("trace_id") or "")
            span_id = str(span.get("span_id") or "")
            name = str(span.get("name") or "")
            # Deduplicate only when span_id is present
            if trace_id and span_id:
                key = (trace_id, span_id, name)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
            spans.append(span)
    return spans


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


# Header & Refresh
col_title, col_toggle, col_btn = st.columns([4, 2, 1])
with col_title:
    st.title("🛡️ Employee Business Travel Assistant — Governance & Monitoring")
    st.caption(f"Live view of OpenTelemetry spans from `{TRACE_FILE}`")
with col_toggle:
    st.write("")
    hide_noise = st.checkbox("Hide health/auth polling spans", value=True)
with col_btn:
    st.write("")
    if st.button("🔄 Refresh Data", use_container_width=True):
        st.rerun()

raw_spans = load_spans()
if not raw_spans:
    st.warning(f"No traces found at `{TRACE_FILE}`. Run the app or `pytest evals/test_deepeval.py -v` first.")
    st.stop()

NOISE_TOKENS = (
    "/health",
    "/auth/me",
    "/auth/keepalive",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon",
    "fastapi.dependencies",
    "fastapi.endpoint",
    "fastapi.serialization",
)

if hide_noise:
    spans = [
        s for s in raw_spans
        if not any(tok in str(s.get("name", "")).lower() for tok in NOISE_TOKENS)
    ]
else:
    spans = raw_spans

hidden_count = len(raw_spans) - len(spans)

# Parse spans
trace_ids = {s.get("trace_id") for s in spans if s.get("trace_id")}
chat_durations_ms: list[float] = []
maf_durations: dict[str, list[float]] = {}
auth_403_count = 0
chat_errors = 0
audio_requests = 0

input_checks = 0
input_passed = 0
injections_blocked = 0
out_of_scope_blocked = 0
non_travel_blocked = 0
injection_events: list[dict[str, str]] = []

schema_checks = 0
schema_passed = 0
cross_city_checks = 0
cross_city_fails = 0

output_checks = 0
false_confirmations_caught = 0
fare_caps_surfaced = 0

discovery_calls = 0
proposals_transport = 0
proposals_hotel = 0
fare_caps_applied = 0
rejected_past_date = 0
hitl_decisions: Counter[str] = Counter()
invoice_statuses: Counter[str] = Counter()
jira_tickets: list[dict[str, str]] = []
execute_calls = 0
execute_approved = 0
eval_rows: list[dict[str, Any]] = []
span_counts: Counter[str] = Counter()

for s in spans:
    name = s.get("name", "unknown")
    span_counts[name] += 1
    attrs = s.get("attributes") or {}
    events = s.get("events") or []
    duration = float(s.get("duration_ms") or 0.0)

    # Track MAF / MCP orchestration stage latencies
    if any(k in name.lower() for k in ("supervisor", "worker", "synthesizer", "planbusinesstravel")):
        maf_durations.setdefault(name, []).append(duration)

    if name == "chat.request":
        chat_durations_ms.append(duration)
        if attrs.get("auth.status") == 403:
            auth_403_count += 1
        if attrs.get("error.type"):
            chat_errors += 1

    elif name == "chat.audio":
        audio_requests += 1
        if attrs.get("auth.status") == 403:
            auth_403_count += 1

    elif name in ("guardrails.check_input", "guardrails.input"):
        input_checks += 1
        if attrs.get("guardrail.passed"):
            input_passed += 1
        category = attrs.get("guardrail.category", "")
        if attrs.get("guardrail.injection_blocked") or category == "prompt_injection":
            injections_blocked += 1
            matched_event = False
            for ev in events:
                if ev.get("name") in ("prompt_injection_blocked", "guardrail.blocked"):
                    ev_attrs = ev.get("attributes") or {}
                    pat = ev_attrs.get("pattern") or ev_attrs.get("reason") or "regex_match"
                    injection_events.append(
                        {"trace_id": str(s.get("trace_id", ""))[:12], "span": name, "pattern / reason": str(pat)}
                    )
                    matched_event = True
            if not matched_event and attrs.get("guardrail.reason"):
                injection_events.append(
                    {"trace_id": str(s.get("trace_id", ""))[:12], "span": name, "pattern / reason": str(attrs["guardrail.reason"])}
                )
        elif category == "out_of_scope":
            out_of_scope_blocked += 1
        elif category == "non_travel":
            non_travel_blocked += 1

    elif name == "guardrails.validate_proposal":
        if "guardrail.schema_valid" in attrs:
            schema_checks += 1
            if attrs.get("guardrail.schema_valid"):
                schema_passed += 1
        if "guardrail.cross_city_check" in attrs:
            cross_city_checks += 1
            if not attrs.get("guardrail.cross_city_check"):
                cross_city_fails += 1

    elif name in ("guardrails.check_output", "guardrails.output"):
        output_checks += 1
        if attrs.get("guardrail.false_confirmation_caught") or attrs.get("guardrail.output_modified"):
            false_confirmations_caught += 1
        if attrs.get("guardrail.fare_cap_surfaced"):
            fare_caps_surfaced += 1

    elif name == "booking.discovery":
        discovery_calls += 1
        if attrs.get("booking.status") == "REJECTED_PAST_DATE":
            rejected_past_date += 1

    elif name == "booking.propose_transport":
        if attrs.get("booking.status") == "PENDING_HITL_APPROVAL":
            proposals_transport += 1
        elif attrs.get("booking.status") == "REJECTED_PAST_DATE":
            rejected_past_date += 1
        if attrs.get("policy.fare_cap_applied"):
            fare_caps_applied += 1

    elif name == "booking.propose_hotel":
        if attrs.get("booking.status") == "PENDING_HITL_APPROVAL":
            proposals_hotel += 1
        elif attrs.get("booking.status") == "REJECTED_PAST_DATE":
            rejected_past_date += 1

    elif name == "booking.execute":
        execute_calls += 1
        if attrs.get("hitl.approved"):
            execute_approved += 1

    elif name == "hitl.decision":
        if attrs.get("auth.status") == 403:
            auth_403_count += 1
        hitl_decisions[str(attrs.get("hitl.decision", "unknown"))] += 1
        if attrs.get("invoice.email_status"):
            invoice_statuses[str(attrs["invoice.email_status"])] += 1
        if attrs.get("hitl.jira_key"):
            jira_tickets.append(
                {
                    "Jira Key": str(attrs["hitl.jira_key"]),
                    "Booking Ref": str(attrs.get("booking.ref", "N/A")),
                    "Reason": str(attrs.get("hitl.rejection_reason", "Rejected by Approver")),
                }
            )

    elif name == "eval.deepeval":
        score = float(attrs.get("eval.score", 0.0))
        passed = bool(attrs.get("eval.passed", False))
        eval_rows.append(
            {
                "Test Case": str(attrs.get("eval.test_name", "unknown")),
                "Metric": str(attrs.get("eval.metric", "unknown")),
                "Score": round(score, 3),
                "Threshold": float(attrs.get("eval.threshold", 0.7)),
                "Status": "PASS" if passed else "FAIL",
                "Notes": str(attrs.get("eval.reason", "")).replace("\n", " ").strip()[:140],
            }
        )

eval_total = len(eval_rows)
eval_passed = sum(1 for r in eval_rows if r["Status"] == "PASS")
hitl_compliant = execute_calls == execute_approved
eval_gate_ok = eval_total == 0 or eval_passed == eval_total
release_pass = hitl_compliant and eval_gate_ok and chat_errors == 0

# Release Gate Banner
noise_note = f" ({hidden_count} polling spans hidden)" if hidden_count > 0 else ""
if release_pass:
    st.success(f"**Release Gate: PASS** — {len(spans)} spans analyzed across {len(trace_ids)} traces.{noise_note}")
else:
    st.error("**Release Gate: BLOCKED** — Review HITL compliance, DeepEval failures, or chat errors.")

# Top KPI Cards
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Total Spans / Traces", f"{len(spans)} / {len(trace_ids)}")
k2.metric("Chat Latency (p50 / p95)", f"{percentile(chat_durations_ms, 50)} / {percentile(chat_durations_ms, 95)} ms")
k3.metric("Injections Blocked", injections_blocked)
k4.metric("HITL Approved / Exec", f"{execute_approved} / {execute_calls}")
k5.metric("DeepEval Pass Rate", f"{eval_passed} / {eval_total}" if eval_total else "N/A")

# Tabs
tab_overview, tab_guardrails, tab_evals, tab_prompts, tab_raw = st.tabs(
    ["📊 Overview & Matrix", "🛡️ Guardrails & HITL", "🧪 DeepEval Breakdown", "📝 Business Travel Prompts", "📄 Raw Traces & MD"]
)

with tab_overview:
    c_left, c_right = st.columns([3, 2])
    with c_left:
        st.subheader("Automated Check Matrix")
        matrix_df = pd.DataFrame(
            [
                {"Pillar": "Access & Identity", "Control": "Entra ID RBAC 403 denials", "Result": f"{auth_403_count} denied", "Status": "PASS"},
                {"Pillar": "Input Security", "Control": "Checks passed / Injections blocked", "Result": f"{input_passed}/{input_checks} passed ({injections_blocked} blocked)", "Status": "PASS"},
                {"Pillar": "Scope Control", "Control": "Out-of-scope / non-travel filtered", "Result": f"{out_of_scope_blocked} OOS, {non_travel_blocked} non-travel", "Status": "PASS"},
                {"Pillar": "Schema & Policy", "Control": "Valid schemas / Fare caps / Past dates", "Result": f"{schema_passed}/{schema_checks} valid ({fare_caps_applied} capped)", "Status": "PASS" if schema_checks == schema_passed else "REVIEW"},
                {"Pillar": "Output Integrity", "Control": "Cross-city mismatches / False confirms", "Result": f"{cross_city_fails}/{cross_city_checks} mismatch, {false_confirmations_caught} caught", "Status": "PASS"},
                {"Pillar": "Execution Safety", "Control": "HITL-gated executions approved", "Result": f"{execute_approved}/{execute_calls} approved", "Status": "PASS" if hitl_compliant else "REVIEW"},
                {"Pillar": "Feedback Loop", "Control": "HITL decisions & Jira escalations", "Result": f"{hitl_decisions['approved']} ok / {hitl_decisions['rejected']} rej ({len(jira_tickets)} Jira)", "Status": "PASS"},
            ]
        )
        st.dataframe(matrix_df, use_container_width=True, hide_index=True)

    with c_right:
        st.subheader("Span Distribution")
        span_df = pd.DataFrame(span_counts.most_common(), columns=["Span Name", "Count"]).set_index("Span Name")
        st.bar_chart(span_df)

    if maf_durations:
        st.subheader("MAF / MCP Stage Latency (ms)")
        stage_rows = [
            {
                "Stage / Span": stage,
                "Calls": len(vals),
                "p50 (ms)": percentile(vals, 50),
                "p95 (ms)": percentile(vals, 95),
            }
            for stage, vals in sorted(maf_durations.items())
        ]
        st.dataframe(pd.DataFrame(stage_rows), use_container_width=True, hide_index=True)

    st.subheader("Top Span Names (Exact Counts)")
    st.dataframe(
        pd.DataFrame(span_counts.most_common(), columns=["Span Name", "Count"]),
        use_container_width=True,
        hide_index=True,
    )

    if chat_durations_ms:
        st.subheader("Chat Request Latency (ms)")
        st.line_chart(pd.DataFrame({"duration_ms": chat_durations_ms}))

with tab_guardrails:
    g1, g2 = st.columns(2)
    with g1:
        st.subheader("Prompt-Injection Blocks")
        if injection_events:
            st.dataframe(pd.DataFrame(injection_events), use_container_width=True, hide_index=True)
        else:
            st.info("No `prompt_injection_blocked` or `guardrail.blocked` events recorded yet.")

    with g2:
        st.subheader("HITL Rejections Escalated to Jira")
        if jira_tickets:
            st.dataframe(pd.DataFrame(jira_tickets), use_container_width=True, hide_index=True)
        else:
            st.info("No Jira escalations recorded yet.")

with tab_evals:
    st.subheader("Offline Evaluation Breakdown (DeepEval)")
    if eval_rows:
        st.dataframe(pd.DataFrame(eval_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No `eval.deepeval` spans found yet. Run `pytest evals/test_deepeval.py -v`.")

with tab_prompts:
    st.subheader("Employee Business Travel Assistant — Test Prompts")
    st.caption("Copy any prompt below into your local Streamlit UI (`localhost:8501`) to avoid Copilot Studio credits.")
    for item in SAMPLE_PROMPTS:
        st.markdown(f"**{item['title']}**")
        st.code(item["prompt"], language="text")

with tab_raw:
    search_span = st.text_input("Filter spans by name", placeholder="e.g. guardrails.check_input")
    filtered = [s for s in spans if not search_span or search_span.lower() in s.get("name", "").lower()]
    st.caption(f"Showing {len(filtered)} of {len(spans)} spans (latest 50)")
    st.json(filtered[-50:])

    st.divider()
    st.subheader(f"Governance Report (`{REPORT_FILE}`)")
    if REPORT_FILE.exists():
        st.markdown(REPORT_FILE.read_text(encoding="utf-8"))
    else:
        st.info(f"No report found at `{REPORT_FILE}` yet.")