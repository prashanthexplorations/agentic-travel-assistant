from agents.base import run_worker
from core.state import AMAState
from tools.hospitality_tools import find_hotels_and_dining
from tools.booking_tools import book_hotel


def hospitality_node(state: AMAState) -> dict:
    return run_worker(
        state,
        "hospitality",
        (
            "You are the Hospitality specialist in a SANDBOXED MOCK BOOKING PoC. "
            "Step 1: Call `find_hotels_and_dining` (default vegetarian_only=True unless asked otherwise). "
            "Step 2: When both origin city and destination are provided, call `book_hotel` once for EACH "
            "city stay (default to ceil(guests / 2) rooms if unspecified) to create mock booking proposals "
            "(status: PENDING_HITL_APPROVAL). Do NOT return a final text answer until you have called "
            "`book_hotel` for every city stay, and do NOT stop after the first city on a multi-city trip.\n"
            "OUTPUT FORMAT (strictly for the synthesizer — keep it under 80 words):\n"
            "After `book_hotel` returns, reply ONLY with compact bullet points: hotel name, city, dates, "
            "rooms, `booking_ref`, cost, and 2–3 dining options. Do NOT write a trip itinerary, headings, "
            "greetings, or a full Markdown plan."
        ),
        [find_hotels_and_dining, book_hotel],
    )