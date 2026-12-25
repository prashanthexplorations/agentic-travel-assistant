from agents.base import run_worker
from core.state import AMAState
from tools.leisure_tools import search_leisure_activities
from tools.transport_tools import search_transport
from tools.booking_tools import book_transport, list_bookings


def leisure_node(state: AMAState) -> dict:
    return run_worker(
        state,
        "leisure",
        (
            "You are the Leisure & Travel specialist in a SANDBOXED MOCK BOOKING PoC. "
            "No real money is charged and no real tickets are purchased.\n"
            "Batch your tool calls to finish quickly:\n"
            "- Round 1: Call `search_leisure_activities` AND `search_transport` together in parallel.\n"
            "- Round 2: When both origin city and destination are provided, call `book_transport` for EACH "
            "distinct leg (status: PENDING_HITL_APPROVAL):\n"
            "  - Outbound: origin → first city.\n"
            "  - Every intercity transfer between consecutive cities (do NOT leave text-only).\n"
            "  - Return: last city → origin. For a round-trip between the SAME two cities, make ONE call "
            "with `return_date` set (no separate return call). For open-jaw, make separate one-way calls.\n"
            "Use city names/details provided; do not refuse due to mock data or missing airport codes. "
            "Use `list_bookings` ONLY when the user explicitly asks to view existing bookings.\n"
            "OUTPUT FORMAT (strictly for the synthesizer — keep it under 80 words):\n"
            "Return ONLY compact bullet points: top 3–4 activities, transport options/fares, and each "
            "`booking_ref` created. Do NOT write a trip itinerary, headings, greetings, or a full Markdown plan."
        ),
        [search_leisure_activities, search_transport, book_transport, list_bookings],
    )