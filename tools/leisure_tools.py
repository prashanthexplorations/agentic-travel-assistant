import json
from pathlib import Path
from langchain_core.tools import tool

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "activities.json"


@tool
def search_leisure_activities(city: str) -> list[str]:
    """Look up curated corporate hubs, venues, and executive activities for a given city."""
    catalog = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    city_key = city.strip().lower()
    city_title = city.strip().title()
    return catalog.get(
        city_key,
        [
            f"Business district briefing in {city_title}",
            f"Executive networking dinner in {city_title}",
        ],
    )