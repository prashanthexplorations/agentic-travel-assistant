import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from langchain_core.tools import tool

from telemetry import get_tracer

tracer = get_tracer()

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SERVICENOW_PATH = DATA_DIR / "servicenow_tickets.json"
ERP_ENTRIES_PATH = DATA_DIR / "erp_entries.json"

# Mock Workday / HRIS employee directory keyed by Entra ID `oid` (fallback to default profile)
_EMPLOYEE_DIRECTORY = {
    os.getenv("DEMO_USER_OID", "00000000-0000-0000-0000-000000000000"): {
        "employee_id": "EMP-10428",
        "name": "Demo User",
        "email": "demo.user@example.com",
        "department": "Enterprise Architecture",
        "cost_center": "CC-4100-CLOUD-AI",
        "travel_band": "L4-ARCHITECT",
        "allowed_flight_class": "Economy (Flex)",
        "hotel_cap_per_night_inr": 8000,
        "cab_one_way_cap_inr": 5000,
        "cab_round_trip_cap_inr": 10000,
        "reporting_manager": "Demo Manager",
        "manager_email": "demo.manager@example.com",
    }
}

_DEFAULT_EMPLOYEE_PROFILE = {
    "employee_id": "EMP-99999",
    "name": "Employee User",
    "email": "employee@example.com",
    "department": "General",
    "cost_center": "CC-1000-CORP",
    "travel_band": "L2-STANDARD",
    "allowed_flight_class": "Economy",
    "hotel_cap_per_night_inr": 6000,
    "cab_one_way_cap_inr": 5000,
    "cab_round_trip_cap_inr": 10000,
    "reporting_manager": "Department Approver",
    "manager_email": "approver@example.com",
}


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
    tmp_path.replace(path)


def get_employee_profile(user_id: str) -> dict:
    """Mock Workday/HRIS lookup: returns cost center, travel band, caps, and reporting manager."""
    with tracer.start_as_current_span("enterprise.workday.get_profile") as span:
        span.set_attribute("enterprise.system", "workday_mock")
        span.set_attribute("employee.oid", user_id or "local-user")
        profile = _EMPLOYEE_DIRECTORY.get(user_id, _DEFAULT_EMPLOYEE_PROFILE)
        span.set_attribute("employee.cost_center", profile["cost_center"])
        span.set_attribute("employee.travel_band", profile["travel_band"])
        return {**profile, "oid": user_id or "local-user"}


def create_servicenow_ticket(
    booking_ref: str,
    booking_type: str,
    total_inr: int,
    requested_by: str,
    channel: str = "copilot_studio",
    summary: str = "",
) -> dict:
    """Mock ServiceNow REQ/RITM ticket creation for every travel proposal."""
    with tracer.start_as_current_span("enterprise.servicenow.create_ticket") as span:
        tickets = _load_json_list(SERVICENOW_PATH)
        existing = next((t for t in tickets if t.get("booking_ref") == booking_ref), None)
        if existing:
            span.set_attribute("servicenow.ticket_id", existing["ticket_id"])
            span.set_attribute("servicenow.idempotent_hit", True)
            return existing

        profile = get_employee_profile(requested_by)
        ticket_id = f"RITM-{uuid.uuid4().hex[:6].upper()}"
        record = {
            "ticket_id": ticket_id,
            "booking_ref": booking_ref,
            "booking_type": booking_type,
            "status": "OPEN_PENDING_APPROVAL",
            "channel": channel,
            "requested_by_oid": requested_by,
            "employee_id": profile["employee_id"],
            "cost_center": profile["cost_center"],
            "assigned_approver": profile["reporting_manager"],
            "amount_inr": int(total_inr),
            "summary": summary or f"Business travel approval for {booking_ref} ({booking_type})",
            "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        tickets.append(record)
        _save_json_list(SERVICENOW_PATH, tickets)

        span.set_attribute("enterprise.system", "servicenow_mock")
        span.set_attribute("servicenow.ticket_id", ticket_id)
        span.set_attribute("front_door.channel", channel)
        return record


def update_servicenow_ticket(
    booking_ref: str,
    status: str,
    actor_oid: str,
    reason: str = "",
) -> dict | None:
    """Mock ServiceNow ticket update when a manager approves or rejects a booking."""
    with tracer.start_as_current_span("enterprise.servicenow.update_ticket") as span:
        tickets = _load_json_list(SERVICENOW_PATH)
        updated = None
        for t in tickets:
            if t.get("booking_ref") == booking_ref:
                t["status"] = status
                t["decided_by_oid"] = actor_oid
                if reason:
                    t["decision_reason"] = reason
                t["updated_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                updated = t
                break

        if updated:
            _save_json_list(SERVICENOW_PATH, tickets)
            span.set_attribute("servicenow.ticket_id", updated["ticket_id"])
            span.set_attribute("servicenow.status", status)
        return updated


def post_erp_pre_encumbrance(booking: dict, approved_by: str) -> dict:
    """Mock ERP/JDE expense pre-encumbrance entry created on HITL approval."""
    with tracer.start_as_current_span("enterprise.erp.pre_encumbrance") as span:
        entries = _load_json_list(ERP_ENTRIES_PATH)
        booking_ref = booking["booking_ref"]
        existing = next((e for e in entries if e.get("booking_ref") == booking_ref), None)
        if existing:
            return existing

        profile = get_employee_profile(booking.get("created_by", approved_by))
        amount_inr = int(
            booking.get("total_fare_inr")
            if booking.get("type") == "transport"
            else booking.get("total_cost_inr", 0)
        )
        entry_id = f"ERP-{uuid.uuid4().hex[:6].upper()}"
        record = {
            "entry_id": entry_id,
            "booking_ref": booking_ref,
            "cost_center": profile["cost_center"],
            "travel_band": profile["travel_band"],
            "gl_account": "6210-TRAVEL-EXPENSE",
            "amount_inr": amount_inr,
            "currency": "INR",
            "status": "PRE_ENCUMBERED",
            "approved_by": approved_by,
            "posted_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        entries.append(record)
        _save_json_list(ERP_ENTRIES_PATH, entries)

        span.set_attribute("enterprise.system", "erp_jde_mock")
        span.set_attribute("erp.entry_id", entry_id)
        span.set_attribute("erp.cost_center", profile["cost_center"])
        span.set_attribute("erp.amount_inr", amount_inr)
        return record


def list_servicenow_tickets(user_id: str | None = None) -> list[dict]:
    tickets = _load_json_list(SERVICENOW_PATH)
    if not user_id:
        return tickets
    return [t for t in tickets if t.get("requested_by_oid") in (None, "local-user", user_id)]


def list_erp_entries() -> list[dict]:
    return _load_json_list(ERP_ENTRIES_PATH)


@tool
def lookup_employee_travel_policy(user_id: str = "local-user") -> dict:
    """Read-only Workday/HRIS tool: returns the employee's cost center, travel band, and policy caps."""
    return get_employee_profile(user_id)