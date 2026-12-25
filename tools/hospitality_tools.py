import json
from pathlib import Path
from langchain_core.tools import tool

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "hotels.json"


@tool
def find_hotels_and_dining(city: str, max_price_per_night: int, vegetarian_only: bool = False) -> dict:
    """Find executive hotels and dining options filtered by budget."""
    catalog = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    city_key = city.strip().lower()
    entry = catalog.get(
        city_key,
        {
            "hotels": [{"name": f"Executive Business Hotel ({city.title()})", "price_per_night": 15000, "rating": 4.4}],
            "dining": ["City Executive Lounge", "Signature Grill"],
        },
    )
    hotels = [h for h in entry.get("hotels", []) if h.get("price_per_night", 0) <= max_price_per_night] or entry.get("hotels", [])[:1]
    dining = entry.get("dining", [])
    return {
        "city": city.title(),
        "hotels": hotels,
        "dining": dining,
    }