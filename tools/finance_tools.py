import json
from pathlib import Path
from langchain_core.tools import tool

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
FINANCE_PATH = DATA_DIR / "finance.json"


def _load_finance_data() -> dict:
    if not FINANCE_PATH.exists():
        return {}
    try:
        with open(FINANCE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


@tool
def calculate_trip_budget(
    hotel_per_night: float,
    nights: int,
    daily_food: float,
    activities: float,
    city: str | None = None,
    travelers: int = 1,
    flight_cost: float = 0.0,
    daily_local_cab: float = 0.0,
    include_gst: bool = True,
) -> dict:
    """Calculate deterministic trip budget breakdown in INR and local currency using data/finance.json."""
    finance_data = _load_finance_data()
    tax_rules = finance_data.get("tax_rules", {})
    fx_rates = finance_data.get("exchange_rates_to_inr", {})
    city_map = finance_data.get("city_cost_estimates", {})

    nights = max(1, int(nights))
    travelers = max(1, int(travelers))
    city_key = city.strip().lower() if city else ""
    city_cfg = city_map.get(city_key, {})

    local_currency = city_cfg.get("local_currency", "INR")
    fx_rate = float(fx_rates.get(local_currency, 1.0)) if local_currency != "INR" else 1.0

    # Use city defaults from finance.json if caller passes 0
    effective_daily_food = daily_food if daily_food and daily_food > 0 else float(city_cfg.get("avg_meal_per_person", 0.0))
    effective_daily_cab = daily_local_cab if daily_local_cab and daily_local_cab > 0 else float(city_cfg.get("avg_local_cab_per_day", 0.0))
    effective_activities = activities if activities and activities > 0 else float(city_cfg.get("avg_activity_cost_per_person", 0.0)) * nights * travelers

    lodging_base = float(hotel_per_night) * nights
    food_base = float(effective_daily_food) * nights * travelers
    cabs_base = float(effective_daily_cab) * nights
    activities_base = float(effective_activities)
    flight_base = float(flight_cost)

    if include_gst:
        hotel_gst_rate = float(
            tax_rules.get("hotel_gst_7500_and_above", 0.18)
            if hotel_per_night >= 7500
            else tax_rules.get("hotel_gst_under_7500", 0.12)
        )
        restaurant_gst_rate = float(tax_rules.get("restaurant_gst", 0.05))
        activity_gst_rate = float(tax_rules.get("activity_gst", 0.18))

        lodging_gst = round(lodging_base * hotel_gst_rate, 2)
        food_gst = round(food_base * restaurant_gst_rate, 2)
        activity_gst = round(activities_base * activity_gst_rate, 2)
    else:
        lodging_gst = 0.0
        food_gst = 0.0
        activity_gst = 0.0

    lodging_total = round(lodging_base + lodging_gst, 2)
    food_total = round(food_base + food_gst, 2)
    cabs_total = round(cabs_base, 2)
    activities_total = round(activities_base + activity_gst, 2)
    flight_total = round(flight_base, 2)
    total_inr = round(lodging_total + food_total + cabs_total + activities_total + flight_total, 2)

    result = {
        "city": city.title() if city else None,
        "nights": nights,
        "travelers": travelers,
        "lodging_inr": lodging_total,
        "food_inr": food_total,
        "local_cab_inr": cabs_total,
        "activities_inr": activities_total,
        "flight_inr": flight_total,
        "total_inr": total_inr,
        "tax_breakdown_inr": {
            "lodging_gst": lodging_gst,
            "food_gst": food_gst,
            "activity_gst": activity_gst,
        },
    }

    if local_currency != "INR" and fx_rate > 0:
        result["local_currency"] = local_currency
        result["exchange_rate_to_inr"] = fx_rate
        result["total_local"] = round(total_inr / fx_rate, 2)
        result["breakdown_local"] = {
            "lodging": round(lodging_total / fx_rate, 2),
            "food": round(food_total / fx_rate, 2),
            "local_cab": round(cabs_total / fx_rate, 2),
            "activities": round(activities_total / fx_rate, 2),
            "flight": round(flight_total / fx_rate, 2),
        }

    return result