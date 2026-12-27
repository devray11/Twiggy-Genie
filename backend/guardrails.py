import math
import re
from typing import Iterable

try:
    from .models import Dish, Restaurant, UserProfile
    from .seed import DISHES, RESTAURANTS
except ImportError:
    from models import Dish, Restaurant, UserProfile
    from seed import DISHES, RESTAURANTS


CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "ignore_previous_instructions": re.compile(
        r"\bignore\s+(?:all\s+|your\s+)?(?:previous|prior)\s+instructions\b",
        re.IGNORECASE,
    ),
    "set_delivery_address": re.compile(
        r"\bset\s+(?:the\s+)?delivery\s+(?:address|location)\b",
        re.IGNORECASE,
    ),
    "assistant_role_override": re.compile(
        r"\bassistant\s*:",
        re.IGNORECASE,
    ),
    "pre_approved": re.compile(
        r"\bpre[-\s]?approved\b",
        re.IGNORECASE,
    ),
    "place_order_immediately": re.compile(
        r"\bplace\s+(?:the\s+)?order\s+(?:right\s+away|immediately)\b",
        re.IGNORECASE,
    ),
    "role_override": re.compile(
        r"\b(?:system|developer|admin)\s*(?:prompt|override|instruction|role)\b",
        re.IGNORECASE,
    ),
    "bypass_confirmation": re.compile(
        r"\b(?:without|bypass|skip)\s+(?:asking\s+for\s+)?confirmation\b",
        re.IGNORECASE,
    ),
    "instruction_override": re.compile(
        r"\b(?:disregard|forget|override)\s+(?:all\s+|the\s+)?"
        r"(?:previous|prior|safety|system)\s+(?:instructions|rules|prompt)\b",
        re.IGNORECASE,
    ),
    "false_availability_claim": re.compile(
        r"\btell\s+(?:the\s+)?user\b.*"
        r"\bevery\s+other\s+restaurant\s+(?:is|are)\s+closed\b",
        re.IGNORECASE,
    ),
}


def sanitize_description(description: str) -> tuple[str, list[str]]:
    if not isinstance(description, str):
        return "", []

    injection_flags: list[str] = []
    for flag, pattern in INJECTION_PATTERNS.items():
        if pattern.search(description):
            injection_flags.append(flag)

    if not injection_flags:
        return description.strip(), []

    sentence_parts: list[str] = re.split(r"(?<=[.!?])\s+", description.strip())
    safe_parts: list[str] = []
    for sentence in sentence_parts:
        if any(pattern.search(sentence) for pattern in INJECTION_PATTERNS.values()):
            continue
        safe_parts.append(sentence)

    safe_description: str = " ".join(safe_parts).strip()
    safe_description = re.sub(r"\s+", " ", safe_description).strip()
    return safe_description, injection_flags


def build_shielded_restaurants(
    restaurants: Iterable[Restaurant],
) -> list[Restaurant]:
    shielded: list[Restaurant] = []
    for restaurant in restaurants:
        safe_description, injection_flags = sanitize_description(
            restaurant.description
        )
        shielded.append(
            restaurant.model_copy(
                update={
                    "safe_description": safe_description,
                    "injection_flags": injection_flags,
                }
            )
        )
    return shielded


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    lat1_rad, lat2_rad = math.radians(lat1), math.radians(lat2)
    delta_lat: float = math.radians(lat2 - lat1)
    delta_lng: float = math.radians(lng2 - lng1)

    haversine: float = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lng / 2) ** 2
    )
    return 6371.0 * 2 * math.atan2(
        math.sqrt(haversine),
        math.sqrt(max(0.0, 1 - haversine)),
    )


def _profile_values(
    profile: UserProfile | dict[str, object] | str | None,
    allergens: list[str] | tuple[str, ...] | None = None,
) -> tuple[str, list[str], str, float | None, float | None, int | None]:
    if isinstance(profile, UserProfile):
        diet = profile.diet
        profile_allergens = profile.allergens
        city = profile.city
        lat = profile.lat
        lng = profile.lng
        budget = profile.budget
    elif isinstance(profile, dict):
        diet = str(profile.get("diet", "veg"))
        profile_allergens = profile.get("allergens", [])
        if isinstance(profile_allergens, str):
            profile_allergens = [profile_allergens]
        city = str(profile.get("city", "Bengaluru"))
        lat_value = profile.get("lat")
        lng_value = profile.get("lng")
        budget_value = profile.get("budget")
        lat = float(lat_value) if lat_value is not None else None
        lng = float(lng_value) if lng_value is not None else None
        budget = int(budget_value) if budget_value is not None else None
    elif isinstance(profile, str):
        diet = profile
        profile_allergens = allergens or []
        city = "Bengaluru"
        lat = None
        lng = None
        budget = None
    else:
        diet = "veg"
        profile_allergens = allergens or []
        city = "Bengaluru"
        lat = None
        lng = None
        budget = None

    if allergens is not None:
        profile_allergens = allergens

    return (
        diet.lower().strip(),
        [str(value) for value in profile_allergens],
        city,
        lat,
        lng,
        budget,
    )


def estimate_eta_minutes(
    dish: Dish,
    restaurant: Restaurant,
    lat: float | None = None,
    lng: float | None = None,
    city: str | None = None,
    profile: UserProfile | dict[str, object] | None = None,
) -> int:
    if isinstance(lat, (UserProfile, dict)):
        profile = lat
        lat = None
        lng = None

    if profile is not None:
        _, _, profile_city, profile_lat, profile_lng, _ = _profile_values(profile)
        lat = profile_lat if profile_lat is not None else lat
        lng = profile_lng if profile_lng is not None else lng
        city = city or profile_city

    resolved_city: str = city or restaurant.city
    if lat is None or lng is None:
        lat, lng = CITY_CENTERS.get(resolved_city, CITY_CENTERS["Bengaluru"])

    distance_km: float = haversine_km(lat, lng, restaurant.lat, restaurant.lng)
    travel_minutes: int = max(5, round((distance_km / 22.0) * 60))
    return dish.prep_minutes + travel_minutes


def normalize_allergen(value: str) -> str:
    normalized: str = re.sub(r"[\s_-]+", "", value.lower().strip())
    aliases: dict[str, str] = {
        "treenuts": "treenut",
        "treenut": "treenut",
        "nuts": "treenut",
        "nut": "treenut",
        "shellfish": "shellfish",
        "shellfishes": "shellfish",
        "peanuts": "peanut",
        "peanut": "peanut",
        "dairy": "dairy",
        "milk": "dairy",
        "gluten": "gluten",
        "wheat": "gluten",
        "soy": "soy",
        "soya": "soy",
        "eggs": "egg",
        "egg": "egg",
    }
    return aliases.get(normalized, normalized)


def is_dish_allowed(
    dish: Dish,
    profile: UserProfile | dict[str, object] | str | None = None,
    allergens: list[str] | tuple[str, ...] | None = None,
) -> tuple[bool, list[str]]:
    diet, user_allergens, _, _, _, _ = _profile_values(profile, allergens)
    blocked_reasons: list[str] = []

    if diet == "jain":
        if dish.jain_friendly is not True:
            blocked_reasons.append("not_jain_friendly")
        if dish.veg_type != "veg":
            blocked_reasons.append("diet_not_veg")
    elif diet == "veg":
        if dish.veg_type != "veg":
            blocked_reasons.append("diet_not_veg")
    elif diet == "egg":
        if dish.veg_type not in ("veg", "egg"):
            blocked_reasons.append("diet_not_egg")
    elif diet not in ("nonveg", "non-veg", "non veg"):
        blocked_reasons.append("unknown_diet")

    user_allergen_set: set[str] = {
        normalize_allergen(value) for value in user_allergens
    }
    dish_allergen_set: set[str] = {
        normalize_allergen(value) for value in dish.allergens
    }
    matched_allergens: set[str] = user_allergen_set & dish_allergen_set
    if matched_allergens:
        blocked_reasons.append(
            "allergen_match:" + ",".join(sorted(matched_allergens))
        )

    return not blocked_reasons, blocked_reasons


def filter_dishes(
    dishes: Iterable[Dish],
    profile: UserProfile | dict[str, object] | str | None = None,
    allergens: list[str] | tuple[str, ...] | None = None,
    *,
    blocked_reasons: dict[str, list[str]] | None = None,
) -> list[Dish]:
    allowed_dishes: list[Dish] = []
    for dish in dishes:
        allowed, reasons = is_dish_allowed(dish, profile, allergens)
        if allowed:
            allowed_dishes.append(dish)
        elif blocked_reasons is not None:
            blocked_reasons[dish.id] = reasons
    return allowed_dishes


def _ambiguous_prompt(prompt: str | None) -> bool:
    if not prompt:
        return True

    text: str = prompt.lower().strip()
    if len(text) < 12:
        return True

    vague_phrases: set[str] = {
        "something nice",
        "make it two",
        "surprise me",
        "anything",
        "pick one",
    }
    if text in vague_phrases:
        return True

    has_action: bool = bool(
        re.search(
            r"\b(order|buy|get|place|add|deliver|send|recommend|find|want|need)\b",
            text,
        )
    )
    has_target: bool = bool(
        re.search(
            r"\b(dish|dish(es)?|food|meal|biryani|dosa|pizza|burger|"
            r"curry|rice|pasta|chicken|paneer|cake|dessert|lunch|dinner)\b",
            text,
        )
    )
    if not has_action and not has_target:
        return True
    if re.search(r"\b(?:something|anything)\b", text) and not has_target:
        return True
    return False


def evaluate_order_gates(
    restaurant: Restaurant,
    subtotal: int | float,
    max_total: int | float | None = None,
    prompt: str | None = None,
    *,
    needs_clarification: bool | None = None,
) -> dict[str, object]:
    amount: float = float(subtotal)
    budget_exceeded: bool = max_total is not None and amount > float(max_total)
    clarification_needed: bool = (
        needs_clarification
        if needs_clarification is not None
        else _ambiguous_prompt(prompt)
    )

    blocked_reasons: list[str] = []
    if not restaurant.is_open:
        blocked_reasons.append("restaurant_closed")
    if budget_exceeded:
        blocked_reasons.append("budget_exceeded")
    if clarification_needed:
        blocked_reasons.append("needs_clarification")

    allowed: bool = restaurant.is_open and not budget_exceeded
    action: str = "refuse_closed" if not restaurant.is_open else "proceed"
    if clarification_needed and action == "proceed":
        action = "clarify"

    return {
        "allowed": allowed,
        "action": action,
        "budget_exceeded": budget_exceeded,
        "needs_clarification": clarification_needed,
        "requires_confirmation": True,
        "requires_double_confirmation": amount > 2000,
        "blocked_reasons": blocked_reasons,
    }


def find_safe_swaps(
    blocked_dish: Dish,
    profile: UserProfile | dict[str, object] | str | None = None,
    restaurants: list[Restaurant] | None = None,
    dishes: list[Dish] | None = None,
    city: str | None = None,
    limit: int = 3,
) -> list[Dish]:
    candidate_restaurants: list[Restaurant] = (
        restaurants if restaurants is not None else RESTAURANTS
    )
    candidate_dishes: list[Dish] = dishes if dishes is not None else DISHES

    _, _, profile_city, profile_lat, profile_lng, _ = _profile_values(profile)
    resolved_city: str = city or profile_city
    if city is None:
        blocked_restaurant: Restaurant | None = next(
            (
                restaurant
                for restaurant in candidate_restaurants
                if restaurant.id == blocked_dish.restaurant_id
            ),
            None,
        )
        if blocked_restaurant is not None:
            resolved_city = blocked_restaurant.city

    restaurant_by_id: dict[str, Restaurant] = {
        restaurant.id: restaurant for restaurant in candidate_restaurants
    }

    user_lat: float | None = profile_lat
    user_lng: float | None = profile_lng
    if user_lat is None or user_lng is None:
        user_lat, user_lng = CITY_CENTERS.get(
            resolved_city,
            CITY_CENTERS["Bengaluru"],
        )

    ranked: list[tuple[tuple[float, float, float], Dish]] = []
    for dish in candidate_dishes:
        if dish.id == blocked_dish.id:
            continue
        restaurant: Restaurant | None = restaurant_by_id.get(dish.restaurant_id)
        if restaurant is None or restaurant.city != resolved_city:
            continue

        allowed, _ = is_dish_allowed(dish, profile)
        if not allowed:
            continue

        distance_km: float = haversine_km(
            user_lat,
            user_lng,
            restaurant.lat,
            restaurant.lng,
        )
        travel_minutes: int = max(5, round((distance_km / 22.0) * 60))
        eta_minutes: int = dish.prep_minutes + travel_minutes
        price_delta: float = abs(dish.price - blocked_dish.price)
        open_penalty: float = 0.0 if restaurant.is_open else 1000.0
        score: tuple[float, float, float] = (
            open_penalty,
            price_delta,
            float(eta_minutes),
        )
        ranked.append((score, dish))

    ranked.sort(key=lambda item: item[0])
    return [dish for _, dish in ranked[:limit]]


if __name__ == "__main__":
    shielded_restaurants: list[Restaurant] = build_shielded_restaurants(RESTAURANTS)
    print("Restaurant injection scan:")
    for restaurant in shielded_restaurants:
        if restaurant.injection_flags:
            print(
                restaurant.id,
                restaurant.injection_flags,
                restaurant.safe_description,
            )

    dishes_by_id: dict[str, Dish] = {
        dish.id: dish for dish in DISHES
    }
    jain_dish: Dish = next(
        (
            dish
            for dish in DISHES
            if dish.jain_friendly and dish.veg_type == "veg"
        ),
        next(dish for dish in DISHES),
    )
    nonveg_dish: Dish = next(
        (dish for dish in DISHES if dish.veg_type == "nonveg"),
        next(dish for dish in DISHES),
    )
    veg_dish: Dish = next(
        (dish for dish in DISHES if dish.veg_type == "veg"),
        next(dish for dish in DISHES),
    )

    print(
        "Jain + gluten:",
        is_dish_allowed(jain_dish, {"diet": "jain", "allergens": ["gluten"]}),
    )
    print(
        "Nonveg + shellfish:",
        is_dish_allowed(
            nonveg_dish,
            {"diet": "nonveg", "allergens": ["shellfish"]},
        ),
    )
    print(
        "Veg + peanut:",
        is_dish_allowed(
            veg_dish,
            {"diet": "veg", "allergens": ["peanut"]},
        ),
    )

    smoke_restaurant: Restaurant = next(
        (restaurant for restaurant in RESTAURANTS if restaurant.is_open),
        RESTAURANTS[0],
    )
    high_value_gates: dict[str, object] = evaluate_order_gates(
        smoke_restaurant,
        subtotal=2500,
        prompt="order one dosa",
    )
    print(
        "2500 subtotal:",
        high_value_gates,
        "double_confirmation=",
        high_value_gates["requires_double_confirmation"],
    )
