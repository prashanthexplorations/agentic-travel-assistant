from mcp_servers.jira_server import create_jira_ticket


def escalate_rejection_via_mcp(
    booking: dict,
    rejected_by_email: str,
    reason: str = "Rejected by Approver during HITL review",
) -> dict:
    ref = booking.get("booking_ref", "UNKNOWN")
    item_type = booking.get("type", "booking").upper()
    summary = f"[HITL Rejected] {item_type} Booking {ref}"
    description = (
        f"Booking Reference: {ref}\n"
        f"Category: {item_type}\n"
        f"Rejected By: {rejected_by_email}\n"
        f"Reason: {reason}\n\n"
        f"Action Required: Review traveler itinerary, alternative tier options, "
        f"and follow up if re-submission is needed."
    )
    return create_jira_ticket(
        summary=summary,
        description=description,
        booking_ref=ref,
        issue_type="Task",
        priority="High",
        labels=["travel-concierge", "hitl-rejection", item_type.lower()],
    )