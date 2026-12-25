import json
import random
import re
import uuid
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from langchain_core.tools import tool

from telemetry import get_tracer

tracer = get_tracer()

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
BOOKINGS_PATH = DATA_DIR / "bookings.json"
PENDING_PATH = DATA_DIR / "pending_proposals.json"
FINANCE_PATH = DATA_DIR / "finance.json"

# Server-side user context populated from Entra ID `oid` in api.py (never exposed to the LLM)
_CURRENT_USER_ID: ContextVar[str] = ContextVar("current_user_id", default="local-user")


def set_current_user_id(user_id: str):
    """Bind the authenticated user's oid for the current request and return the reset token."""
    return _CURRENT_USER_ID.set(user_id)


def reset_current_user_id(token) -> None:
    """Reset the user context after the request finishes."""
    _CURRENT_USER_ID.reset(token)


_INDIA_CITIES = {
    "pune", "mumbai", "bengaluru", "bangalore", "hyderabad", "kolkata",
    "chennai", "delhi", "new delhi", "gurugram", "gurgaon", "noida",
    "ahmedabad", "kochi", "jaipur", "udaipur", "mysore", "mysuru",
    "coimbatore", "indore", "chandigarh", "thiruvananthapuram", "trivandrum",
    "goa", "lonavala", "agra", "varanasi", "jodhpur", "jaisalmer",
    "mahabaleshwar", "aurangabad", "shimla", "manali", "rishikesh",
    "amritsar", "srinagar", "ladakh", "munnar", "alleppey", "coorg",
    "hampi", "madurai", "ooty", "darjeeling", "gangtok", "shillong",
    "andaman", "rann of kutch", "khajuraho", "tirupati",
}

_FLIGHT_DEFAULTS = {
    "indigo": {"prefix": "6E", "fare_per_pax_rt": 9604, "baggage": "15 kg check-in / 7 kg cabin"},
    "air india": {"prefix": "AI", "fare_per_pax_rt": 10850, "baggage": "20 kg check-in / 7 kg cabin"},
    "vistara": {"prefix": "UK", "fare_per_pax_rt": 11200, "baggage": "15 kg check-in / 7 kg cabin"},
    "akasa": {"prefix": "QP", "fare_per_pax_rt": 9100, "baggage": "15 kg check-in / 7 kg cabin"},
}

_INTL_FLIGHT_DEFAULTS = {
    "air india": {"prefix": "AI", "fare_per_pax_rt": 340000, "baggage": "2 x 32 kg check-in / 12 kg cabin"},
    "emirates": {"prefix": "EK", "fare_per_pax_rt": 380000, "baggage": "2 x 32 kg check-in / 14 kg cabin"},
    "lufthansa": {"prefix": "LH", "fare_per_pax_rt": 360000, "baggage": "2 x 32 kg check-in / 16 kg cabin"},
    "singapore airlines": {"prefix": "SQ", "fare_per_pax_rt": 370000, "baggage": "40 kg check-in / 14 kg cabin"},
    "british airways": {"prefix": "BA", "fare_per_pax_rt": 365000, "baggage": "2 x 32 kg check-in / 14 kg cabin"},
    "united": {"prefix": "UA", "fare_per_pax_rt": 350000, "baggage": "2 x 32 kg check-in / 14 kg cabin"},
    "qatar airways": {"prefix": "QR", "fare_per_pax_rt": 375000, "baggage": "40 kg check-in / 15 kg cabin"},
}

_MODE_DEFAULTS = {
    "flight": {"prefix": "FLT", "class": "Economy (Flex)", "policy": "Free cancellation up to 24 hrs before departure"},
    "train": {"prefix": "PNR", "class": "3A - AC 3 Tier", "policy": "Standard IRCTC cancellation charges apply"},
    "bus": {"prefix": "BUS", "class": "AC Sleeper", "policy": "50% refund up to 12 hrs before departure"},
    "taxi": {"prefix": "TAX", "class": "Sedan AC", "policy": "Free cancellation up to 2 hrs before pickup"},
    "cab": {"prefix": "TAX", "class": "SUV AC", "policy": "Free cancellation up to 2 hrs before pickup"},
    "road": {"prefix": "TAX", "class": "SUV AC", "policy": "Free cancellation up to 2 hrs before pickup"},
}

_CIRCUIT_DEFAULTS = {
    "rajasthan": {
        "hub": "Jaipur",
        "circuit": ["Jaipur", "Jodhpur", "Udaipur"],
        "split_note": "Jaipur (3 nights) → Jodhpur (3 nights) → Udaipur (3 nights)",
        "flight_rt_per_pax": 9800,
        "local_suv_per_day": 3500,
    },
    "goa": {
        "hub": "Goa (Mopa / Dabolim)",
        "circuit": ["North Goa", "South Goa"],
        "split_note": "North Goa & South Goa beach circuit",
        "flight_rt_per_pax": 6500,
        "local_suv_per_day": 2800,
    },
    "kerala": {
        "hub": "Kochi",
        "circuit": ["Munnar", "Thekkady", "Alleppey", "Kochi"],
        "split_note": "Munnar → Thekkady → Alleppey backwaters → Kochi",
        "flight_rt_per_pax": 9200,
        "local_suv_per_day": 3200,
    },
}

_TIER_RATES_PER_ROOM_NIGHT = {
    "budget": {"label": "Budget (3★ Clean Hotels)", "hotel_rate": 3200, "meals_per_pax_day": 600},
    "mid-range": {"label": "Mid-Range (4★ Boutique / Heritage)", "hotel_rate": 6500, "meals_per_pax_day": 1100},
    "luxury": {"label": "Luxury (5★ Executive / Flagship)", "hotel_rate": 18000, "meals_per_pax_day": 4500},
}

_INVALID_ORIGINS = {"", "unknown", "tbd", "n/a", "none", "null", "not specified", "unspecified"}


def _clean_text(value: str, max_len: int = 80) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", str(value)).strip()
    return cleaned[:max_len]


def _load_finance_data() -> dict:
    if not FINANCE_PATH.exists():
        return {}
    try:
        with open(FINANCE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _is_international_route(origin: str, destination: str) -> bool:
    orig_key = _clean_text(origin, 60).lower()
    dest_key = _clean_text(destination, 60).lower()
    return (orig_key not in _INDIA_CITIES) or (dest_key not in _INDIA_CITIES)


def _get_hotel_gst_rate(rate_per_night_inr: int, finance_data: dict) -> float:
    tax_rules = finance_data.get("tax_rules", {})
    if rate_per_night_inr >= 7500:
        return float(tax_rules.get("hotel_gst_7500_and_above", 0.18))
    return float(tax_rules.get("hotel_gst_under_7500", 0.12))


def _parse_date(date_str: str | None) -> date | None:
    if not date_str:
        return None
    cleaned = _clean_text(date_str, 30)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _is_past_date(date_str: str | None) -> bool:
    """Return True if date_str parses cleanly to a calendar date before today."""
    parsed = _parse_date(date_str)
    return bool(parsed and parsed < date.today())


def _load_json_list(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def _save_json_list(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)
    tmp_path.replace(path)  # atomic replace on same filesystem


def _load_bookings() -> list[dict]:
    return _load_json_list(BOOKINGS_PATH)


def _save_bookings(records: list[dict]) -> None:
    _save_json_list(BOOKINGS_PATH, records)


def _store_pending_proposal(proposal: dict) -> None:
    pending = _load_json_list(PENDING_PATH)
    ref = proposal["booking_ref"]
    pending = [p for p in pending if p.get("booking_ref") != ref]
    pending.append(proposal)
    _save_json_list(PENDING_PATH, pending)


def _gen_ref(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


@tool
def search_trip_options(
    origin: str,
    destination: str,
    start_date: str,
    days: int,
    passengers: int = 2,
    tier: str = "all",
    transport_mode: str = "flight",
) -> dict:
    """Read-only discovery tool: returns 1 to 3 priced draft trip packages using sensible defaults.

    ALWAYS call this tool FIRST on broad trip planning requests (e.g., "10-day Rajasthan trip from Pune")
    instead of asking clarifying questions about budget, exact cities, or room configuration.
    Does NOT create a pending HITL booking proposal.
    """
    with tracer.start_as_current_span("booking.discovery") as span:
        origin_clean = _clean_text(origin, 60).title()
        dest_clean = _clean_text(destination, 60)
        dest_key = dest_clean.lower()
        days = max(2, min(int(days), 21))
        nights = days - 1
        passengers = max(1, min(int(passengers), 100))
        rooms = max(1, (passengers + 1) // 2)  # default 2 pax per double room
        mode_key = _clean_text(transport_mode, 20).lower()
        is_intl = _is_international_route(origin_clean, dest_clean)
        finance_data = _load_finance_data()
        city_estimates = finance_data.get("city_cost_estimates", {}).get(dest_key, {})
        fx_rates = finance_data.get("exchange_rates_to_inr", {})
        local_currency = city_estimates.get("local_currency", "INR")
        fx_rate = float(fx_rates.get(local_currency, 1.0)) if local_currency != "INR" else 1.0

        span.set_attribute("booking.stage", "discovery")
        span.set_attribute("trip.origin", origin_clean)
        span.set_attribute("trip.destination", dest_clean.title())
        span.set_attribute("trip.days", days)
        span.set_attribute("trip.passengers", passengers)
        span.set_attribute("trip.is_international", is_intl)

        if _is_past_date(start_date):
            span.set_attribute("booking.status", "REJECTED_PAST_DATE")
            return {
                "status": "REJECTED_PAST_DATE",
                "error": f"Start date '{start_date}' has already passed. Please provide a future date.",
            }

        parsed_start = _parse_date(start_date)
        end_date_str = (parsed_start + timedelta(days=nights)).strftime("%Y-%m-%d") if parsed_start else "TBD"
        start_date_str = parsed_start.strftime("%Y-%m-%d") if parsed_start else _clean_text(start_date, 20)

        default_flight_rt = 350000 if is_intl else 8500
        default_cab_per_day = int(city_estimates.get("avg_local_cab_per_day", 15000 if is_intl else 3000))

        circuit = _CIRCUIT_DEFAULTS.get(
            dest_key,
            {
                "hub": dest_clean.title(),
                "circuit": [dest_clean.title()],
                "split_note": f"{dest_clean.title()} ({nights} nights)",
                "flight_rt_per_pax": default_flight_rt,
                "local_suv_per_day": default_cab_per_day,
            },
        )

        # Intercity transport estimate
        if mode_key == "train" and not is_intl:
            intercity_total = 3200 * passengers
            transport_label = "AC 3-Tier Train (Round-trip)"
        elif mode_key in ("cab", "taxi", "road") and not is_intl:
            vehicles = max(1, (passengers + 5) // 6)
            intercity_total = min(10000, 8000) * vehicles
            transport_label = f"Private AC SUV ({vehicles} vehicle, Round-trip)"
        else:
            intercity_total = circuit["flight_rt_per_pax"] * passengers
            transport_label = (
                "Business Class Flight (Round-trip)"
                if is_intl
                else "Economy Flight (IndiGo/Air India, Round-trip)"
            )

        local_transfer_total = circuit["local_suv_per_day"] * days * max(1, (passengers + 5) // 6)

        requested_tiers = list(_TIER_RATES_PER_ROOM_NIGHT.keys())
        if tier and tier.strip().lower() in _TIER_RATES_PER_ROOM_NIGHT:
            requested_tiers = [tier.strip().lower()]

        packages = []
        for t_key in requested_tiers:
            t_cfg = _TIER_RATES_PER_ROOM_NIGHT[t_key]
            hotel_rate = t_cfg["hotel_rate"]
            if is_intl and t_key == "luxury":
                hotel_rate = max(hotel_rate, 38000)
            hotel_subtotal = hotel_rate * nights * rooms
            if dest_key in _INDIA_CITIES:
                tax_rate = _get_hotel_gst_rate(hotel_rate, finance_data)
            else:
                tax_rate = float(city_estimates.get("hotel_tax_rate", 0.165))
            hotel_tax = round(hotel_subtotal * tax_rate)
            hotel_total = hotel_subtotal + hotel_tax
            default_meal = 12500 if is_intl else t_cfg["meals_per_pax_day"]
            meal_rate = int(city_estimates.get("avg_meal_per_person", default_meal))
            meals_est = meal_rate * passengers * days
            grand_total = intercity_total + local_transfer_total + hotel_total + meals_est

            pkg = {
                "tier": t_key,
                "label": t_cfg["label"],
                "estimated_total_inr": grand_total,
                "breakdown_inr": {
                    "intercity_transport": intercity_total,
                    "local_suv_and_transfers": local_transfer_total,
                    "hotels_incl_tax": hotel_total,
                    "estimated_meals_and_sightseeing": meals_est,
                },
                "hotel_rate_per_room_night_inr": hotel_rate,
                "hotel_tax_rate_pct": round(tax_rate * 100, 2),
            }
            if local_currency != "INR" and fx_rate > 0:
                pkg["local_currency"] = local_currency
                pkg["exchange_rate_to_inr"] = fx_rate
                pkg["estimated_total_local"] = round(grand_total / fx_rate, 2)
            packages.append(pkg)

        span.set_attribute("booking.status", "DRAFT_OPTIONS_READY")
        span.set_attribute("trip.package_count", len(packages))

        return {
            "status": "DRAFT_OPTIONS_READY",
            "origin": origin_clean,
            "destination": dest_clean.title(),
            "primary_hub": circuit["hub"],
            "suggested_circuit": circuit["circuit"],
            "split_note": circuit["split_note"],
            "start_date": start_date_str,
            "end_date": end_date_str,
            "days": days,
            "nights": nights,
            "passengers": passengers,
            "assumed_rooms": rooms,
            "transport_mode": transport_label,
            "is_international": is_intl,
            "local_currency": local_currency,
            "exchange_rate_to_inr": fx_rate,
            "assumptions": (
                f"Assumed defaults (editable): {circuit['split_note']}, "
                f"{rooms} double rooms, {transport_label}."
            ),
            "packages": packages,
            "next_step": (
                "Present these options clearly to the user and ask which tier they prefer "
                "before calling book_transport and book_hotel for HITL approval."
            ),
        }


def execute_approved_booking(booking_ref: str, approved_by: str = "local-user") -> dict:
    """Commit a server-stored pending proposal to data/bookings.json (idempotent on booking_ref)."""
    with tracer.start_as_current_span("booking.execute") as span:
        span.set_attribute("booking.stage", "execute")
        span.set_attribute("booking.ref", booking_ref)
        span.set_attribute("hitl.required", True)
        span.set_attribute("hitl.approved_by", approved_by)

        records = _load_bookings()
        existing = next((r for r in records if r.get("booking_ref") == booking_ref), None)
        if existing:
            if existing.get("created_by") not in (None, "local-user", approved_by):
                span.set_attribute("hitl.approved", False)
                span.set_attribute("auth.error", "ownership_mismatch")
                raise PermissionError("You are not authorized to access this booking.")
            span.set_attribute("hitl.approved", True)
            span.set_attribute("booking.idempotent_hit", True)
            return existing

        pending = _load_json_list(PENDING_PATH)
        proposal = next((p for p in pending if p.get("booking_ref") == booking_ref), None)
        if not proposal:
            span.set_attribute("hitl.approved", False)
            span.set_attribute("auth.error", "proposal_not_found")
            raise ValueError(f"No pending proposal found for booking_ref={booking_ref}.")

        if proposal.get("created_by") not in (None, "local-user", approved_by):
            span.set_attribute("hitl.approved", False)
            span.set_attribute("auth.error", "ownership_mismatch")
            raise PermissionError("You are not authorized to approve this booking.")

        record = {
            **proposal,
            "status": "CONFIRMED (MOCK - HITL APPROVED)",
            "approved_by": approved_by,
            "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        records.append(record)
        _save_bookings(records)

        remaining = [p for p in pending if p.get("booking_ref") != booking_ref]
        _save_json_list(PENDING_PATH, remaining)

        span.set_attribute("hitl.approved", True)
        span.set_attribute("booking.idempotent_hit", False)
        return record


@tool
def book_transport(
    mode: str,
    origin: str,
    destination: str,
    departure_date: str,
    operator: str,
    passengers: int,
    total_fare_inr: int,
    return_date: str | None = None,
    service_no: str | None = None,
    travel_class: str | None = None,
    excluded_operators: list[str] | None = None,
) -> dict:
    """Propose a transport booking (flight, train, bus, or taxi). Requires HITL approval before persisting.

    Do NOT call this tool if the user has not explicitly stated their departure/origin city.
    """
    with tracer.start_as_current_span("booking.propose_transport") as span:
        span.set_attribute("booking.stage", "proposal")
        span.set_attribute("booking.type", "transport")
        origin_clean = _clean_text(origin, 60)
        if origin_clean.lower() in _INVALID_ORIGINS:
            span.set_attribute("booking.status", "MISSING_REQUIRED_INFO")
            return {
                "status": "MISSING_REQUIRED_INFO",
                "message": (
                    "Origin city was not specified. Do NOT guess or assume a default city. "
                    "Ask the user which city they are departing from before calling book_transport."
                ),
            }

        if _is_past_date(departure_date):
            span.set_attribute("booking.status", "REJECTED_PAST_DATE")
            return {
                "status": "REJECTED_PAST_DATE",
                "error": f"Departure date '{departure_date}' has already passed. Please provide a future date.",
            }
        if return_date and _is_past_date(return_date):
            span.set_attribute("booking.status", "REJECTED_PAST_DATE")
            return {
                "status": "REJECTED_PAST_DATE",
                "error": f"Return date '{return_date}' has already passed. Please provide a future date.",
            }

        user_id = _CURRENT_USER_ID.get()
        dest_clean = _clean_text(destination, 60)
        is_intl = _is_international_route(origin_clean, dest_clean)
        mode_key = _clean_text(mode, 20).lower()
        # Normalize free-text LLM modes (e.g. "Road / Private Taxi ") to canonical keys
        if "flight" in mode_key or "air" in mode_key:
            mode_key = "flight"
        elif "train" in mode_key or "rail" in mode_key:
            mode_key = "train"
        elif "bus" in mode_key or "coach" in mode_key:
            mode_key = "bus"
        elif any(k in mode_key for k in ("taxi", "cab", "road", "suv", "car")):
            mode_key = "taxi"

        mode_meta = _MODE_DEFAULTS.get(
            mode_key,
            {"prefix": "TRV", "class": "Standard", "policy": "Subject to operator cancellation policy"},
        )
        operator_clean = _clean_text(operator, 50)
        op_key = operator_clean.lower()
        span.set_attribute("booking.mode", mode_key)
        span.set_attribute("booking.is_international", is_intl)

        if excluded_operators:
            blocked = {_clean_text(op, 50).lower() for op in excluded_operators}
            if op_key in blocked:
                span.set_attribute("booking.status", "REJECTED_USER_PREFERENCE")
                return {
                    "status": "REJECTED_USER_PREFERENCE",
                    "error": f"{operator_clean} is excluded by your trip preferences. Please select another operator.",
                }

        passengers = max(1, min(int(passengers), 100))
        if is_intl:
            flight_meta = _INTL_FLIGHT_DEFAULTS.get(
                op_key,
                {"prefix": "AI", "fare_per_pax_rt": 350000, "baggage": "2 x 32 kg check-in / 14 kg cabin"},
            )
        else:
            flight_meta = _FLIGHT_DEFAULTS.get(
                op_key,
                {"prefix": "6E", "fare_per_pax_rt": 9500, "baggage": "15 kg check-in / 7 kg cabin"},
            )

        if not service_no:
            if mode_key == "flight":
                service_no = f"{flight_meta['prefix']}-{random.randint(100, 999)}"
            elif mode_key == "train":
                service_no = f"{random.randint(12000, 22999)}"
            else:
                service_no = f"{mode_meta['prefix']}-{random.randint(10, 99)}"

        if not travel_class:
            travel_class = "Business Class (Flex)" if (mode_key == "flight" and is_intl) else mode_meta["class"]

        is_vehicle = mode_key in ("taxi", "road", "cab")
        payload_fare_note: str | None = None

        if is_vehicle:
            # Price per vehicle (1 cab/SUV for up to 6 pax) and cap at ₹8,000–₹10,000 RT (both ways)
            vehicles = max(1, (passengers + 5) // 6)
            max_per_vehicle = 10000 if return_date else 5000
            default_per_vehicle = 8000 if return_date else 4000
            quoted_fare = int(total_fare_inr) if total_fare_inr and total_fare_inr > 0 else 0

            if quoted_fare <= 0:
                total_fare_inr = default_per_vehicle * vehicles
            elif quoted_fare > max_per_vehicle * vehicles:
                total_fare_inr = max_per_vehicle * vehicles
                payload_fare_note = (
                    f"Company cab policy cap applied: ₹{max_per_vehicle:,}/vehicle "
                    f"(original quote was ₹{quoted_fare:,})."
                )
            else:
                total_fare_inr = quoted_fare

            base_fare = round(total_fare_inr / 1.12)
            taxes_and_fees = total_fare_inr - base_fare
        elif not total_fare_inr or total_fare_inr <= 0 or (mode_key == "flight" and is_intl and int(total_fare_inr) < 50000 * passengers):
            if mode_key == "flight":
                per_pax = flight_meta["fare_per_pax_rt"] if return_date else round(flight_meta["fare_per_pax_rt"] * 0.55)
            elif mode_key == "train":
                per_pax = 3200 if return_date else 1600
            else:
                per_pax = 2500 if return_date else 1250
            base_fare = per_pax * passengers
            taxes_and_fees = round(base_fare * 0.12)
            total_fare_inr = base_fare + taxes_and_fees
        else:
            total_fare_inr = max(1, int(total_fare_inr))
            base_fare = round(total_fare_inr / 1.12)
            taxes_and_fees = total_fare_inr - base_fare

        payload = {
            "booking_ref": _gen_ref(mode_meta["prefix"]),
            "type": "transport",
            "mode": mode_key.title(),
            "status": "PENDING_HITL_APPROVAL",
            "created_by": user_id,
            "origin": origin_clean.title(),
            "destination": dest_clean.title(),
            "departure_date": _clean_text(departure_date, 20),
            "return_date": _clean_text(return_date, 20) if return_date else None,
            "operator": operator_clean,
            "service_no": _clean_text(service_no, 20),
            "travel_class": _clean_text(travel_class, 40),
            "passengers": passengers,
            "fare_breakdown_inr": {
                "base_fare": base_fare,
                "taxes_and_fees": taxes_and_fees,
                "total": total_fare_inr,
            },
            "total_fare_inr": total_fare_inr,
            "cancellation_policy": mode_meta["policy"],
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

        if mode_key == "flight":
            payload["baggage_allowance"] = flight_meta["baggage"]

        if is_vehicle and payload_fare_note:
            payload["fare_note"] = payload_fare_note

        _store_pending_proposal(payload)

        span.set_attribute("booking.ref", payload["booking_ref"])
        span.set_attribute("booking.status", payload["status"])
        span.set_attribute("booking.total_inr", total_fare_inr)
        span.set_attribute("policy.fare_cap_applied", bool(payload_fare_note))
        return payload


@tool
def book_hotel(
    hotel_name: str,
    city: str,
    check_in: str,
    check_out: str,
    guests: int,
    nights: int,
    rate_per_night_inr: int,
    rooms: int = 1,
) -> dict:
    """Propose a hotel reservation. Requires HITL approval before persisting."""
    with tracer.start_as_current_span("booking.propose_hotel") as span:
        span.set_attribute("booking.stage", "proposal")
        span.set_attribute("booking.type", "hotel")
        city_clean = _clean_text(city, 60)
        city_key = city_clean.lower()
        span.set_attribute("booking.city", city_clean.title())

        if _is_past_date(check_in) or _is_past_date(check_out):
            span.set_attribute("booking.status", "REJECTED_PAST_DATE")
            return {
                "status": "REJECTED_PAST_DATE",
                "error": f"Hotel dates ({check_in} to {check_out}) include a past date. Please provide future dates.",
            }

        user_id = _CURRENT_USER_ID.get()
        finance_data = _load_finance_data()
        city_cfg = finance_data.get("city_cost_estimates", {}).get(city_key, {})
        fx_rates = finance_data.get("exchange_rates_to_inr", {})
        local_currency = city_cfg.get("local_currency", "INR")
        fx_rate = float(fx_rates.get(local_currency, 1.0)) if local_currency != "INR" else 1.0
        is_india = city_key in _INDIA_CITIES

        guests = max(1, min(int(guests), 100))
        nights = max(1, min(int(nights), 30))
        rooms = max(1, min(int(rooms), 50))
        rate_per_night_inr = int(rate_per_night_inr) if rate_per_night_inr and rate_per_night_inr > 0 else 3500

        room_subtotal = rate_per_night_inr * nights * rooms
        if is_india:
            tax_rate = _get_hotel_gst_rate(rate_per_night_inr, finance_data)
            tax_label = f"GST ({round(tax_rate * 100)}%)"
        else:
            tax_rate = float(city_cfg.get("hotel_tax_rate", 0.165))
            tax_label = f"Local Occupancy & City Tax ({round(tax_rate * 100, 2)}%)"

        tax_amount = round(room_subtotal * tax_rate)
        total_cost_inr = room_subtotal + tax_amount

        rate_breakdown = {
            "rate_per_night": rate_per_night_inr,
            "room_subtotal": room_subtotal,
            "tax_label": tax_label,
            "tax_rate_pct": round(tax_rate * 100, 2),
            "tax_amount": tax_amount,
            "total": total_cost_inr,
        }

        payload = {
            "booking_ref": _gen_ref("HTL"),
            "type": "hotel",
            "status": "PENDING_HITL_APPROVAL",
            "created_by": user_id,
            "hotel_name": _clean_text(hotel_name, 100),
            "city": city_clean.title(),
            "check_in": _clean_text(check_in, 20),
            "check_out": _clean_text(check_out, 20),
            "nights": nights,
            "rooms": rooms,
            "guests": guests,
            "room_type": "Executive King Room (Breakfast Included)",
            "rate_breakdown_inr": rate_breakdown,
            "total_cost_inr": total_cost_inr,
            "cancellation_policy": "Free cancellation up to 48 hrs prior to check-in",
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

        if local_currency != "INR" and fx_rate > 0:
            payload["local_currency"] = local_currency
            payload["exchange_rate_to_inr"] = fx_rate
            payload["rate_per_night_local"] = round(rate_per_night_inr / fx_rate, 2)
            payload["total_cost_local"] = round(total_cost_inr / fx_rate, 2)

        _store_pending_proposal(payload)

        span.set_attribute("booking.ref", payload["booking_ref"])
        span.set_attribute("booking.status", payload["status"])
        span.set_attribute("booking.total_inr", total_cost_inr)
        return payload


@tool
def list_bookings() -> list[dict]:
    """List confirmed (HITL-approved) mock transport and hotel bookings for the current user."""
    user_id = _CURRENT_USER_ID.get()
    return [r for r in _load_bookings() if r.get("created_by") in (None, "local-user", user_id)]