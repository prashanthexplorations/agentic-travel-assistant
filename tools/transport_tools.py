import hashlib
import json
from pathlib import Path
from langchain_core.tools import tool

# Optional metadata paths (tool still works even if these files don't exist)
BASE_DIR = Path(__file__).resolve().parent.parent
ACTIVITIES_PATH = BASE_DIR / "data" / "activities.json"
LOCATIONS_PATH = BASE_DIR / "data" / "locations.json"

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

# Maps all 25 international corporate hubs from activities.json to their flight corridor
_REGION_MAP = {
    # North America
    "new york": "north_america",
    "san francisco": "north_america",
    "chicago": "north_america",
    "boston": "north_america",
    "houston": "north_america",
    "los angeles": "north_america",
    "toronto": "north_america",
    # Latin America
    "sao paulo": "latin_america",
    "mexico city": "latin_america",
    # Europe
    "london": "europe",
    "paris": "europe",
    "frankfurt": "europe",
    "amsterdam": "europe",
    "madrid": "europe",
    "istanbul": "europe",
    # Middle East & Africa
    "dubai": "middle_east_africa",
    "riyadh": "middle_east_africa",
    "johannesburg": "middle_east_africa",
    # APAC & Australia
    "singapore": "apac_australia",
    "tokyo": "apac_australia",
    "seoul": "apac_australia",
    "hong kong": "apac_australia",
    "shanghai": "apac_australia",
    "beijing": "apac_australia",
    "sydney": "apac_australia",
}

# Generic mode definitions — edit or move to config/JSON to add/change providers
MODE_TEMPLATES = {
    "flight": {
        "base_fares": [4200, 5100, 3900, 4600, 4350],
        "fare_spread": 2400,
        "providers": [
            {"carrier": "IndiGo", "prefix": "6E", "depart": "06:20", "arrive": "08:35", "duration": "2h 15m"},
            {"carrier": "Air India", "prefix": "AI", "depart": "12:15", "arrive": "14:35", "duration": "2h 20m"},
            {"carrier": "Air India Express", "prefix": "IX", "depart": "18:45", "arrive": "21:05", "duration": "2h 20m"},
            {"carrier": "Akasa Air", "prefix": "QP", "depart": "09:10", "arrive": "11:25", "duration": "2h 15m"},
            {"carrier": "SpiceJet", "prefix": "SG", "depart": "21:00", "arrive": "23:20", "duration": "2h 20m"},
        ],
    },
    "train": {
        "base_fares": [1450, 980],
        "fare_spread": 650,
        "providers": [
            {"carrier": "Express / Vande Bharat Connect", "prefix": "22", "class": "AC Chair Car (CC)", "depart": "06:00", "arrive": "12:15", "duration": "6h 15m"},
            {"carrier": "Superfast Express", "prefix": "12", "class": "AC 3-Tier (3A)", "depart": "14:30", "arrive": "21:45", "duration": "7h 15m"},
        ],
    },
    "bus": {
        "base_fares": [650, 1150],
        "fare_spread": 500,
        "providers": [
            {"carrier": "State Transport Volvo AC", "bus_type": "AC Semi-Sleeper", "depart": "07:00", "arrive": "11:30", "duration": "4h 30m"},
            {"carrier": "Intercity AC Sleeper", "bus_type": "AC Sleeper", "depart": "21:30", "arrive": "05:30", "duration": "8h 00m"},
        ],
    },
}

# Realistic 2026 one-way Business Class templates (INR) per international corridor
_INTL_FLIGHT_TEMPLATES = {
    "north_america": {
        "base_fares": [195000, 215000, 225000, 205000, 190000, 210000],
        "fare_spread": 35000,
        "providers": [
            {"carrier": "Air India", "prefix": "AI", "depart": "02:30", "arrive": "06:45 (+1)", "duration": "16h 45m", "stops": "Nonstop"},
            {"carrier": "Emirates", "prefix": "EK", "depart": "04:15", "arrive": "13:00", "duration": "19h 15m", "stops": "1 stop (DXB)"},
            {"carrier": "Qatar Airways", "prefix": "QR", "depart": "03:45", "arrive": "12:55", "duration": "19h 40m", "stops": "1 stop (DOH)"},
            {"carrier": "Lufthansa", "prefix": "LH", "depart": "01:55", "arrive": "12:25", "duration": "20h 00m", "stops": "1 stop (FRA)"},
            {"carrier": "United", "prefix": "UA", "depart": "23:40", "arrive": "05:15 (+1)", "duration": "17h 05m", "stops": "1 stop (EWR)"},
            {"carrier": "British Airways", "prefix": "BA", "depart": "02:10", "arrive": "13:30", "duration": "20h 50m", "stops": "1 stop (LHR)"},
        ],
    },
    "latin_america": {
        "base_fares": [225000, 240000, 215000, 230000],
        "fare_spread": 30000,
        "providers": [
            {"carrier": "Emirates", "prefix": "EK", "depart": "04:15", "arrive": "17:20", "duration": "22h 35m", "stops": "1 stop (DXB)"},
            {"carrier": "Qatar Airways", "prefix": "QR", "depart": "03:50", "arrive": "17:10", "duration": "23h 00m", "stops": "1 stop (DOH)"},
            {"carrier": "Lufthansa", "prefix": "LH", "depart": "02:50", "arrive": "18:40", "duration": "24h 20m", "stops": "1 stop (FRA)"},
            {"carrier": "Air France", "prefix": "AF", "depart": "01:35", "arrive": "17:55", "duration": "24h 50m", "stops": "1 stop (CDG)"},
        ],
    },
    "europe": {
        "base_fares": [135000, 148000, 142000, 138000, 132000, 152000],
        "fare_spread": 25000,
        "providers": [
            {"carrier": "Air India", "prefix": "AI", "depart": "02:45", "arrive": "07:55", "duration": "9h 40m", "stops": "Nonstop"},
            {"carrier": "British Airways", "prefix": "BA", "depart": "03:20", "arrive": "08:25", "duration": "9h 35m", "stops": "Nonstop"},
            {"carrier": "Lufthansa", "prefix": "LH", "depart": "02:50", "arrive": "08:00", "duration": "9h 15m", "stops": "Nonstop"},
            {"carrier": "Air France", "prefix": "AF", "depart": "01:40", "arrive": "07:15", "duration": "9h 35m", "stops": "Nonstop"},
            {"carrier": "KLM", "prefix": "KL", "depart": "02:20", "arrive": "07:45", "duration": "9h 25m", "stops": "1 stop (AMS)"},
            {"carrier": "Virgin Atlantic", "prefix": "VS", "depart": "04:05", "arrive": "09:10", "duration": "9h 35m", "stops": "Nonstop"},
        ],
    },
    "middle_east_africa": {
        "base_fares": [65000, 62000, 68000, 58000, 72000],
        "fare_spread": 18000,
        "providers": [
            {"carrier": "Emirates", "prefix": "EK", "depart": "04:30", "arrive": "06:15", "duration": "3h 15m", "stops": "Nonstop"},
            {"carrier": "Etihad Airways", "prefix": "EY", "depart": "04:50", "arrive": "06:40", "duration": "3h 20m", "stops": "Nonstop"},
            {"carrier": "Qatar Airways", "prefix": "QR", "depart": "03:45", "arrive": "05:35", "duration": "3h 50m", "stops": "Nonstop"},
            {"carrier": "Air India", "prefix": "AI", "depart": "08:15", "arrive": "10:15", "duration": "3h 30m", "stops": "Nonstop"},
            {"carrier": "Saudia", "prefix": "SV", "depart": "05:25", "arrive": "07:45", "duration": "4h 50m", "stops": "1 stop (JED/RUH)"},
        ],
    },
    "apac_australia": {
        "base_fares": [115000, 108000, 118000, 125000, 132000],
        "fare_spread": 24000,
        "providers": [
            {"carrier": "Singapore Airlines", "prefix": "SQ", "depart": "23:45", "arrive": "07:45 (+1)", "duration": "5h 30m", "stops": "Nonstop"},
            {"carrier": "Air India", "prefix": "AI", "depart": "23:15", "arrive": "07:30 (+1)", "duration": "5h 45m", "stops": "Nonstop"},
            {"carrier": "Cathay Pacific", "prefix": "CX", "depart": "01:30", "arrive": "09:45", "duration": "6h 15m", "stops": "Nonstop / 1 stop (HKG)"},
            {"carrier": "Emirates", "prefix": "EK", "depart": "04:15", "arrive": "16:20", "duration": "10h 35m", "stops": "1 stop (DXB)"},
            {"carrier": "Qantas", "prefix": "QF", "depart": "22:30", "arrive": "14:40 (+1)", "duration": "12h 10m", "stops": "1 stop (SIN/SYD)"},
        ],
    },
}


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _seed(key: str) -> int:
    return int(hashlib.md5(key.encode("utf-8")).hexdigest()[:8], 16)


def _normalize(name: str) -> str:
    return name.strip().lower()


def _is_international_route(orig: dict, dest: dict) -> bool:
    return (orig["key"] not in _INDIA_CITIES) or (dest["key"] not in _INDIA_CITIES)


def _get_intl_region(orig: dict, dest: dict) -> str:
    if dest["key"] in _REGION_MAP:
        return _REGION_MAP[dest["key"]]
    if orig["key"] in _REGION_MAP:
        return _REGION_MAP[orig["key"]]
    return "europe"


def _resolve_location(name: str, locations_meta: dict) -> dict:
    key = _normalize(name)
    meta = locations_meta.get(key) or {}
    code = meta.get("iata") or ("".join(ch for ch in key.upper() if ch.isalpha())[:3] or "XXX")
    has_airport = meta.get("has_airport", True)
    airport_note = meta.get("airport_note") or (
        f"Direct/hub airport ({code})" if has_airport else f"Nearest hub airport ({code}) — last-mile transfer needed"
    )
    station = meta.get("rail_station") or f"{name.strip().title()} Junction"
    return {
        "name": name.strip().title(),
        "key": key,
        "code": code,
        "has_airport": has_airport,
        "airport_note": airport_note,
        "rail_station": station,
    }


def _generate_leg_options(mode: str, orig: dict, dest: dict, passengers: int) -> list[dict]:
    if mode == "flight" and orig["code"] == dest["code"]:
        return []

    is_intl = _is_international_route(orig, dest)
    if mode == "flight" and is_intl:
        region = _get_intl_region(orig, dest)
        template = _INTL_FLIGHT_TEMPLATES[region]
    else:
        template = MODE_TEMPLATES[mode]

    seed = _seed(f"{mode}:{orig['key']}:{dest['key']}")
    indirect = mode == "flight" and (not orig["has_airport"] or not dest["has_airport"])
    options = []

    for i, (provider, base_fare) in enumerate(zip(template["providers"], template["base_fares"])):
        fare = base_fare + (2200 if (indirect and not is_intl) else 0) + ((seed + i * 197) % template["fare_spread"])
        entry = {
            "mode": mode.title(),
            "operator": provider["carrier"],
            "depart": provider["depart"],
            "arrive": provider["arrive"],
            "duration": "5h 20m (est. w/ connection)" if (indirect and not is_intl) else provider["duration"],
            "fare_per_pax_inr": fare,
            "total_fare_inr": fare * passengers,
        }
        if mode == "flight":
            entry["flight_no"] = f"{provider['prefix']}-{(seed + i * 137) % 899 + 100}"
            if is_intl:
                entry["travel_class"] = "Business Class (Flex)"
                entry["stops"] = provider.get("stops", "1 stop")
            else:
                entry["stops"] = "1 stop (via hub)" if indirect else "Nonstop"
        elif mode == "train":
            entry["train_no"] = f"{provider['prefix']}{(seed + i * 73) % 899 + 100}"
            entry["from_station"] = orig["rail_station"]
            entry["to_station"] = dest["rail_station"]
            entry["travel_class"] = provider["class"]
        elif mode == "bus":
            entry["bus_type"] = provider["bus_type"]

        options.append(entry)
    return options


def _generate_road_options(orig: dict, dest: dict) -> list[dict]:
    pair = ":".join(sorted([orig["key"], dest["key"]]))
    est_km = 120 + (_seed(f"road:{pair}") % 1650)
    return [
        {
            "mode": "Road / Private Taxi",
            "vehicle": "Sedan",
            "est_distance_km": est_km,
            "est_one_way_fare_inr": est_km * 14,
        },
        {
            "mode": "Road / Private Taxi",
            "vehicle": "SUV",
            "est_distance_km": est_km,
            "est_one_way_fare_inr": est_km * 20,
        },
    ]


@tool
def search_transport(
    origin: str,
    destination: str,
    departure_date: str,
    passengers: int = 1,
    return_date: str | None = None,
    modes: list[str] | None = None,
) -> dict:
    """Generic multi-modal mock transport search (flight, train, bus, road) between any two destinations."""
    locations_meta = _load_json(LOCATIONS_PATH)
    known_destinations = set(_load_json(ACTIVITIES_PATH).keys())

    orig = _resolve_location(origin, locations_meta)
    dest = _resolve_location(destination, locations_meta)
    is_intl = _is_international_route(orig, dest)

    if modes:
        selected_modes = [m.lower() for m in modes]
    else:
        selected_modes = ["flight"] if is_intl else ["flight", "train", "bus", "road"]

    outbound = {}
    for mode in selected_modes:
        if mode in MODE_TEMPLATES:
            outbound[mode] = _generate_leg_options(mode, orig, dest, passengers)
        elif mode == "road":
            outbound["road"] = _generate_road_options(orig, dest)

    result = {
        "source": "generic_mock_transport_dataset",
        "route": f"{orig['name']} ({orig['code']}) -> {dest['name']} ({dest['code']})",
        "is_international": is_intl,
        "in_activities_catalog": {
            "origin": orig["key"] in known_destinations,
            "destination": dest["key"] in known_destinations,
        },
        "origin_info": {"airport": orig["airport_note"], "rail_station": orig["rail_station"]},
        "destination_info": {"airport": dest["airport_note"], "rail_station": dest["rail_station"]},
        "departure_date": departure_date,
        "passengers": passengers,
        "available_modes": selected_modes,
        "outbound": outbound,
    }

    if return_date:
        ret = {}
        for mode in selected_modes:
            if mode in MODE_TEMPLATES:
                ret[mode] = _generate_leg_options(mode, dest, orig, passengers)
            elif mode == "road":
                ret["road"] = _generate_road_options(dest, orig)
        result["return_date"] = return_date
        result["return"] = ret

    return result