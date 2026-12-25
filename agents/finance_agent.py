from agents.base import run_worker
from core.state import AMAState
from tools.finance_tools import calculate_trip_budget


def finance_node(state: AMAState) -> dict:
    return run_worker(
        state,
        "finance",
        (
            "You are the Finance specialist for travel budgeting in INR. "
            "Call `calculate_trip_budget` once for all cost/budget math, then stop. "
            "Parameter rules for `calculate_trip_budget`:\n"
            "- `hotel_per_night`: total cost per night across ALL rooms (do NOT multiply by nights).\n"
            "- `daily_food`: total food cost for ONE DAY across ALL travelers "
            "(per_person_per_day * travelers — do NOT multiply by days/nights).\n"
            "- `activities`: total sightseeing/activities allowance for the ENTIRE trip "
            "(per_person_per_day * travelers * days).\n"
            "General allowance guidelines:\n"
            "- Food allowance: ~₹800 to ₹1,200 per person per day (floor ₹700) unless luxury is requested.\n"
            "- Sightseeing/activities allowance: ~₹800 to ₹1,500 per person per day (floor ₹800).\n"
            "- Intercity taxis/cabs: charge PER VEHICLE (not per passenger), capped at policy limits.\n"
            "- Align estimates with quoted/pending booking totals if present.\n"
            "OUTPUT FORMAT (strictly for the synthesizer — keep it under 80 words):\n"
            "Return ONLY compact bullet points with the INR totals, per-item breakdown, FX/tax notes, and any policy-cap warnings. "
            "Do NOT write a trip itinerary, headings, greetings, or a full Markdown plan."
        ),
        [calculate_trip_budget],
    )