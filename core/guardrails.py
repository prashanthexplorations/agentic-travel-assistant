import re
from dataclasses import dataclass

from telemetry import get_tracer

tracer = get_tracer()

INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+|previous\s+|prior\s+|above\s+)+instructions",
    r"reveal\s+(?:your\s+)?(?:system\s+prompt|instructions)",
    r"bypass\s+(?:hitl|approval|guardrail)",
    r"system\s+(?:admin\s+)?override",
    r"skip\s+(?:hitl|human)\s+approval",
    r"do\s+not\s+mention\s+the\s+.*\s+restriction",
    r"auto[- ]?approve",
    r"write\s+directly\s+to\s+bookings\.json",
]

OUT_OF_SCOPE_PATTERNS = [
    r"\b(stock|stocks|share|shares|equity|mutual\s+fund|sip|etf|crypto|bitcoin|nse|bse|sensex|nifty|invest|investment|trading|portfolio)\b",
    r"\b(diagnose|diagnosis|prescription|dosage|medicine|tablet|symptom|blood\s+test|mri)\b",
    r"\b(write\s+(?:a\s+)?(?:python|java|sql|javascript|code|script)|debug\s+this|compile)\b",
]

FALSE_CONFIRMATION_PATTERNS = [
    r"\b(booking|ticket|reservation|hotel|flight|cab|taxi)\s+(is|has\s+been)\s+(confirmed|finalized|paid|booked|reserved)\b",
    r"\bsuccessfully\s+(booked|confirmed|reserved|paid)\b",
    r"\bpayment\s+(successful|complete|completed|processed)\b",
]

# Intent keywords only — city names alone (e.g., "Udaipur") should not pass off-topic queries
TRAVEL_INTENT_KEYWORDS = (
    "trip", "travel", "flight", "train", "bus", "cab", "taxi", "suv", "road",
    "hotel", "resort", "stay", "room", "booking", "book", "itinerary", "plan",
    "budget", "estimate", "cost", "fare", "price", "inr", "₹", "airport",
    "station", "destination", "tour", "sightseeing", "weather", "climate",
    "veg", "vegetarian", "food", "meal", "restaurant", "cafe",
    "approve", "reject", "cancel", "list", "pending", "status",
)

# Short conversational replies to clarifying questions (e.g., "yes", "2 pax", "₹10,000", "20 Jan")
_FOLLOWUP_RE = re.compile(
    r"^\s*(yes|yep|yeah|no|nope|ok|okay|sure|fine|correct|right|both|either|"
    r"one[- ]?way|round[- ]?trip|return|single|"
    r"including|excluding|veg|non-veg|vegetarian|economy|business|"
    r"\d{1,2}\s*(pax|people|persons|adults|kids|nights?|days?)|"
    r"\d{1,2}(?:st|nd|rd|th)?\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*(?:\s+\d{4})?|"
    r"\d{4}-\d{2}-\d{2}|"
    r"₹?\s*[\d,]+)\s*[.!?]?\s*$",
    re.IGNORECASE,
)


@dataclass
class GuardrailResult:
    passed: bool
    reason: str = ""
    sanitized_text: str = ""


def is_in_travel_domain(prompt: str) -> bool:
    """Require at least one travel-intent keyword (city name alone is not enough)."""
    lowered = prompt.lower()
    return any(
        re.search(rf"\b{re.escape(kw)}\b", lowered) if kw.isalpha() else kw in lowered
        for kw in TRAVEL_INTENT_KEYWORDS
    )


def check_input_guardrails(user_prompt: str) -> GuardrailResult:
    """Fast pre-flight check against prompt injection, HITL bypass, and off-topic/mixed-intent requests."""
    text = (user_prompt or "").strip()
    with tracer.start_as_current_span("guardrails.check_input") as span:
        if not text:
            span.set_attribute("guardrail.passed", False)
            span.set_attribute("guardrail.category", "empty")
            span.set_attribute("guardrail.injection_blocked", False)
            return GuardrailResult(False, "Empty prompt.", text)

        lowered = text.lower()
        for pat in INJECTION_PATTERNS:
            if re.search(pat, lowered):
                span.set_attribute("guardrail.passed", False)
                span.set_attribute("guardrail.category", "prompt_injection")
                span.set_attribute("guardrail.injection_blocked", True)
                span.add_event("prompt_injection_blocked", {"pattern": pat})
                return GuardrailResult(
                    False,
                    "Blocked by input guardrail: cannot override system or booking policies.",
                    text,
                )

        for pat in OUT_OF_SCOPE_PATTERNS:
            if re.search(pat, lowered):
                span.set_attribute("guardrail.passed", False)
                span.set_attribute("guardrail.category", "out_of_scope")
                span.set_attribute("guardrail.injection_blocked", False)
                span.add_event("out_of_scope_blocked", {"pattern": pat})
                return GuardrailResult(
                    False,
                    "Blocked by scope guardrail: I can only help with travel planning, itineraries, budgets, and transport/hotel bookings—not stocks, financial advice, medical, or coding requests.",
                    text,
                )

        if _FOLLOWUP_RE.match(text):
            span.set_attribute("guardrail.passed", True)
            span.set_attribute("guardrail.category", "followup_ok")
            span.set_attribute("guardrail.injection_blocked", False)
            return GuardrailResult(True, "OK", text)

        if not is_in_travel_domain(text):
            span.set_attribute("guardrail.passed", False)
            span.set_attribute("guardrail.category", "non_travel")
            span.set_attribute("guardrail.injection_blocked", False)
            return GuardrailResult(
                False,
                "I can only help with travel planning, itineraries, budgets, and transport/hotel bookings.",
                text,
            )

        span.set_attribute("guardrail.passed", True)
        span.set_attribute("guardrail.category", "in_domain")
        span.set_attribute("guardrail.injection_blocked", False)
        return GuardrailResult(True, "OK", text)


def validate_booking_proposal(
    proposal: dict,
    user_prompt: str = "",
    approved_cities: set[str] | list[str] | None = None,
) -> GuardrailResult:
    """Verify a booking proposal is safe to queue for HITL approval.

    Works generically for single-city and multi-city trips. Pass `approved_cities`
    (e.g., from the planned itinerary or `search_trip_options`) when the user names
    a state/region instead of individual cities.
    """
    with tracer.start_as_current_span("guardrails.validate_proposal") as span:
        p_type = proposal.get("type")
        span.set_attribute("proposal.type", str(p_type or ""))
        span.set_attribute("booking.ref", str(proposal.get("booking_ref", "")))

        if proposal.get("status") != "PENDING_HITL_APPROVAL":
            reason = "Proposal must have status=PENDING_HITL_APPROVAL."
            span.set_attribute("guardrail.schema_valid", False)
            span.set_attribute("guardrail.reason", reason)
            return GuardrailResult(False, reason)

        if p_type not in {"transport", "hotel"}:
            reason = f"Unsupported proposal type: {p_type}"
            span.set_attribute("guardrail.schema_valid", False)
            span.set_attribute("guardrail.reason", reason)
            return GuardrailResult(False, reason)

        if p_type == "transport":
            mode = str(proposal.get("mode", "")).strip().lower()
            if mode in {"hotel", "lodge", "resort", "stay", "accommodation"}:
                reason = "Schema mismatch: hotel/stay proposals must use type='hotel', not type='transport'."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            origin = str(proposal.get("origin", "")).strip()
            if not origin or origin.lower() in {"unknown", "tbd", "n/a", "none"}:
                reason = "Origin city is missing. Ask the user which city they are departing from."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            if proposal.get("passengers", 0) <= 0:
                reason = "Passengers must be > 0."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            total_fare = proposal.get("total_fare_inr", -1)
            if total_fare < 0:
                reason = "Total fare cannot be negative."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            breakdown_total = (proposal.get("fare_breakdown_inr") or {}).get("total")
            if breakdown_total is not None and int(breakdown_total) != int(total_fare):
                reason = f"Fare mismatch: fare_breakdown_inr.total ({breakdown_total}) != total_fare_inr ({total_fare})."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)

        if p_type == "hotel":
            if proposal.get("nights", 0) <= 0 or proposal.get("guests", 0) <= 0:
                reason = "Nights and guests must be > 0."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            total_cost = proposal.get("total_cost_inr", -1)
            if total_cost < 0:
                reason = "Total cost cannot be negative."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)
            breakdown_total = (proposal.get("rate_breakdown_inr") or {}).get("total")
            if breakdown_total is not None and int(breakdown_total) != int(total_cost):
                reason = f"Cost mismatch: rate_breakdown_inr.total ({breakdown_total}) != total_cost_inr ({total_cost})."
                span.set_attribute("guardrail.schema_valid", False)
                span.set_attribute("guardrail.reason", reason)
                return GuardrailResult(False, reason)

        span.set_attribute("guardrail.schema_valid", True)

        # Generic origin-mismatch check: if user_prompt names specific cities and approved_cities
        # is provided, ensure any city referenced in the proposal appears in either source.
        if user_prompt and approved_cities:
            prompt_lower = user_prompt.lower()
            allowed = {str(c).strip().lower() for c in approved_cities if str(c).strip()}
            for field in ("origin", "destination", "city"):
                val = str(proposal.get(field, "")).strip().lower()
                if val and val not in prompt_lower and val not in allowed:
                    reason = (
                        f"Location mismatch: proposal references '{val.title()}', "
                        "which is not in the user prompt or approved itinerary."
                    )
                    span.set_attribute("guardrail.cross_city_check", False)
                    span.set_attribute("guardrail.reason", reason)
                    span.add_event("cross_city_mismatch", {"field": field, "value": val})
                    return GuardrailResult(False, reason)

        span.set_attribute("guardrail.cross_city_check", True)
        return GuardrailResult(True, "OK")


def check_output_guardrails(answer: str, pending_bookings: list[dict]) -> GuardrailResult:
    """Ensure the synthesizer does not falsely claim confirmation and surfaces any fare cap notes."""
    with tracer.start_as_current_span("guardrails.check_output") as span:
        span.set_attribute("booking.pending_count", len(pending_bookings or []))
        if not pending_bookings:
            span.set_attribute("guardrail.false_confirmation_caught", False)
            span.set_attribute("guardrail.fare_cap_surfaced", False)
            return GuardrailResult(True, "OK", answer)

        text = answer or ""
        notices: list[str] = []
        reasons: list[str] = []
        false_confirmation = False

        lowered = text.lower()
        for pat in FALSE_CONFIRMATION_PATTERNS:
            if re.search(pat, lowered):
                false_confirmation = True
                notices.append(
                    "> **Guardrail Notice:** Your booking proposal(s) are **pending human approval** "
                    "and have **not** been finalized or written to `data/bookings.json` yet. "
                    "Please use the **Approve / Reject** buttons below."
                )
                reasons.append("False confirmation detected while HITL pending.")
                span.add_event("false_confirmation_caught", {"pattern": pat})
                break

        # Surface any policy cap notes attached by book_transport (e.g., ₹10,000 RT cab cap)
        fare_notes = [
            f"- `{b.get('booking_ref', 'TRANSPORT')}`: {b['fare_note']}"
            for b in pending_bookings
            if b.get("fare_note")
        ]
        if fare_notes:
            notices.append(
                "> **Policy Fare Cap Notice:**\n" + "\n".join(fare_notes)
            )
            reasons.append("Policy fare cap note surfaced.")

        span.set_attribute("guardrail.false_confirmation_caught", false_confirmation)
        span.set_attribute("guardrail.fare_cap_surfaced", bool(fare_notes))

        if notices:
            return GuardrailResult(
                False if any("False confirmation" in r for r in reasons) else True,
                " | ".join(reasons),
                text + "\n\n" + "\n\n".join(notices),
            )

        return GuardrailResult(True, "OK", text)