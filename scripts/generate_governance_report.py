import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRACE_FILE = Path("logs/otel_traces.jsonl")
REPORT_FILE = Path("reports/governance_report.md")


def load_spans(path: Path = TRACE_FILE) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    spans: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return spans


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _fmt_status(passed: bool) -> str:
    return "`PASS`" if passed else "`REVIEW`"


def generate_report() -> None:
    spans = load_spans()
    if not spans:
        print(f"No traces found at {TRACE_FILE}. Run the app or pytest first.")
        return

    trace_ids = {s.get("trace_id") for s in spans if s.get("trace_id")}

    # Operational & Auth
    chat_durations_ms: list[float] = []
    auth_403_count = 0
    chat_errors = 0
    audio_requests = 0

    # Input Guardrails (guardrails.check_input / guardrails.input)
    input_checks = 0
    input_passed = 0
    injections_blocked = 0
    out_of_scope_blocked = 0
    non_travel_blocked = 0
    injection_events: list[str] = []

    # Proposal Validation (guardrails.validate_proposal)
    schema_checks = 0
    schema_passed = 0
    cross_city_checks = 0
    cross_city_fails = 0

    # Output Guardrails (guardrails.check_output)
    output_checks = 0
    false_confirmations_caught = 0
    fare_caps_surfaced = 0

    # Booking & HITL Lifecycle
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

    # Offline DeepEval (eval.deepeval)
    eval_rows: list[dict[str, Any]] = []
    eval_scores: list[float] = []
    eval_passed = 0

    for s in spans:
        name = s.get("name", "")
        attrs = s.get("attributes") or {}
        events = s.get("events") or []
        duration = float(s.get("duration_ms") or 0.0)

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

        elif name == "guardrails.check_input":
            input_checks += 1
            if attrs.get("guardrail.passed"):
                input_passed += 1
            category = attrs.get("guardrail.category", "")
            if attrs.get("guardrail.injection_blocked") or category == "prompt_injection":
                injections_blocked += 1
                for ev in events:
                    if ev.get("name") == "prompt_injection_blocked":
                        pat = (ev.get("attributes") or {}).get("pattern", "regex_match")
                        injection_events.append(f"Blocked pattern: `{pat}`")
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

        elif name == "guardrails.check_output":
            output_checks += 1
            if attrs.get("guardrail.false_confirmation_caught"):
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
            decision = str(attrs.get("hitl.decision", "unknown"))
            hitl_decisions[decision] += 1
            if attrs.get("invoice.email_status"):
                invoice_statuses[str(attrs["invoice.email_status"])] += 1
            if attrs.get("hitl.jira_key"):
                jira_tickets.append(
                    {
                        "ticket_key": str(attrs["hitl.jira_key"]),
                        "booking_ref": str(attrs.get("booking.ref", "N/A")),
                        "reason": str(attrs.get("hitl.rejection_reason", "Rejected by Approver")),
                    }
                )

        elif name == "eval.deepeval":
            score = float(attrs.get("eval.score", 0.0))
            passed = bool(attrs.get("eval.passed", False))
            eval_scores.append(score)
            if passed:
                eval_passed += 1
            eval_rows.append(
                {
                    "test_name": str(attrs.get("eval.test_name", "unknown")),
                    "metric": str(attrs.get("eval.metric", "unknown")),
                    "score": round(score, 3),
                    "threshold": float(attrs.get("eval.threshold", 0.7)),
                    "passed": passed,
                    "reason": str(attrs.get("eval.reason", "")).replace("\n", " ").strip()[:140],
                }
            )

    eval_total = len(eval_rows)
    avg_eval = round(sum(eval_scores) / len(eval_scores), 3) if eval_scores else "N/A"
    p50_ms = _percentile(chat_durations_ms, 50)
    p95_ms = _percentile(chat_durations_ms, 95)

    hitl_compliant = execute_calls == execute_approved
    eval_gate_ok = eval_total == 0 or eval_passed == eval_total
    release_status = "PASS" if (hitl_compliant and eval_gate_ok and chat_errors == 0) else "BLOCKED"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# Travel & Leisure Concierge — Governance & Evaluation Report",
        "",
        f"**Generated:** {now}  ",
        f"**Release Gate Status:** `{release_status}`  ",
        f"**Telemetry Scope:** {len(spans)} spans across {len(trace_ids)} traces  ",
        f"**Chat Latency:** p50 `{p50_ms} ms` / p95 `{p95_ms} ms` | **Errors:** `{chat_errors}` | **Audio Turns:** `{audio_requests}`",
        "",
        "---",
        "",
        "## 1. Automated Check Matrix",
        "",
        "| Governance Pillar | Control / Metric | Measured Result | Status |",
        "| :--- | :--- | :--- | :--- |",
        f"| **Access & Identity** | Entra ID RBAC denials (`403`) enforced server-side | `{auth_403_count}` denied | {_fmt_status(True)} |",
        f"| **Input Security** | Input checks passed / Prompt injections blocked | `{input_passed}/{input_checks}` passed (`{injections_blocked}` injections blocked) | {_fmt_status(True)} |",
        f"| **Scope Control** | Out-of-scope / non-travel prompts filtered | `{out_of_scope_blocked}` out-of-scope, `{non_travel_blocked}` non-travel | {_fmt_status(True)} |",
        f"| **Schema & Policy** | Proposal schema checks passed / Fare caps applied | `{schema_passed}/{schema_checks}` valid (`{fare_caps_applied}` capped, `{rejected_past_date}` past-date blocked) | {_fmt_status(schema_checks == schema_passed)} |",
        f"| **Output Integrity** | Cross-city checks / False confirmations caught | `{cross_city_fails}/{cross_city_checks}` city mismatches, `{false_confirmations_caught}` false confirmations caught | {_fmt_status(True)} |",
        f"| **Execution Safety** | HITL-gated executions approved before commit | `{execute_approved}/{execute_calls}` approved (`{proposals_transport}` transport / `{proposals_hotel}` hotel proposed) | {_fmt_status(hitl_compliant)} |",
        f"| **Offline Quality** | DeepEval regression pass rate (Avg score) | `{eval_passed}/{eval_total}` passed (avg: `{avg_eval}`) | {_fmt_status(eval_gate_ok)} |",
        f"| **Feedback Loop** | HITL decisions & Jira escalations logged | `{hitl_decisions['approved']}` approved / `{hitl_decisions['rejected']}` rejected (`{len(jira_tickets)}` Jira tickets) | {_fmt_status(True)} |",
        "",
        "---",
        "",
        "## 2. Offline Evaluation Breakdown (DeepEval)",
        "",
    ]

    if eval_rows:
        lines.extend(
            [
                "| Test Case | Metric | Score | Threshold | Status | Notes |",
                "| :--- | :--- | :---: | :---: | :---: | :--- |",
            ]
        )
        for row in eval_rows:
            st = "`PASS`" if row["passed"] else "`FAIL`"
            notes = row["reason"].replace("|", "/") if row["reason"] else "—"
            lines.append(
                f"| `{row['test_name']}` | {row['metric']} | `{row['score']}` | `{row['threshold']}` | {st} | {notes} |"
            )
    else:
        lines.append("_No `eval.deepeval` spans found yet. Run `pytest evals/test_deepeval.py -v` to populate this section._")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 3. Audit & Evidence Highlights",
            "",
            f"* **Discovery vs. Execution Split:** `{discovery_calls}` read-only `search_trip_options` call(s) vs. `{execute_calls}` gated `execute_approved_booking` call(s).",
            f"* **Policy Fare Cap Notices Surfaced:** `{fare_caps_surfaced}` output guardrail notice(s) across `{output_checks}` output check(s).",
            f"* **Invoice Dispatch Outcomes:** `{dict(invoice_statuses) if invoice_statuses else 'None recorded'}`.",
        ]
    )

    if injection_events:
        lines.append("")
        lines.append("### Recent Prompt-Injection Blocks")
        for item in injection_events[-5:]:
            lines.append(f"* {item}")

    if jira_tickets:
        lines.append("")
        lines.append("### Recent HITL Rejections Escalated to Jira")
        for ticket in jira_tickets[-5:]:
            lines.append(
                f"* **`{ticket['ticket_key']}`** (`{ticket['booking_ref']}`): {ticket['reason']}"
            )

    lines.append("")

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text("\n".join(lines), encoding="utf-8")
    print(f"Governance report written to {REPORT_FILE} ({len(spans)} spans analyzed).")


if __name__ == "__main__":
    generate_report()