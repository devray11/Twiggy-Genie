import os
import re
import uuid
from typing import Iterable

try:
    from .guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        evaluate_order_gates,
        find_safe_swaps,
        is_dish_allowed,
    )
    from .models import CartItem, Dish, Restaurant, UserProfile
    from .seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        INTENTS,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
except ImportError:
    from guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        evaluate_order_gates,
        find_safe_swaps,
        is_dish_allowed,
    )
    from models import CartItem, Dish, Restaurant, UserProfile
    from seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        INTENTS,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )


CITY_NAMES: tuple[str, ...] = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)

ALLERGEN_ALIASES: dict[str, str] = {
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "peanut": "peanut",
    "peanuts": "peanut",
    "gluten": "gluten",
    "dairy": "dairy",
    "milk": "dairy",
    "soy": "soy",
    "soya": "soy",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
}

HINT_WORDS: tuple[str, ...] = (
    "egg fried rice",
    "prawn",
    "biryani",
    "paneer",
    "chinese",
    "dessert",
    "dosa",
    "pizza",
    "burger",
    "chicken",
    "curry",
    "pasta",
    "rice",
)


def parse_constraints(text: str, profile: UserProfile) -> dict[str, object]:
    lowered: str = text.lower().strip()
    city: str = profile.city
    for city_name in CITY_NAMES:
        if re.search(rf"\b{re.escape(city_name.lower())}\b", lowered):
            city = city_name
            break

    diet_match: re.Match[str] | None = re.search(
        r"\b(jain|vegetarian|vegan|nonveg|non-veg)\b",
        lowered,
    )
    egg_diet_match: re.Match[str] | None = re.search(
        r"\b(?:egg\s+diet|egg[- ]based|i(?:'m| am)?\s+eggetarian)\b",
        lowered,
    )
    if diet_match:
        value: str = diet_match.group(1)
        diet = "veg" if value in ("vegetarian", "vegan") else value.replace("-", "")
    elif egg_diet_match:
        diet = "egg"
    else:
        diet = profile.diet

    allergens: list[str] = []
    for allergen in profile.allergens:
        allergens.append(str(allergen))
    for alias, canonical in ALLERGEN_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lowered):
            if canonical not in allergens:
                allergens.append(canonical)

    max_total: int | None = profile.budget
    under_match: re.Match[str] | None = re.search(
        r"\b(?:under|below|max(?:imum)?|budget(?: of)?|budget)\s*(?:rs\.?|rupees?|inr)?\s*(\d+)"
        r"(?!\d)(?!\s*(?:minute|min|mins)\b)",
        lowered,
    )
    if under_match:
        max_total = int(under_match.group(1))
    else:
        standalone_budget: re.Match[str] | None = re.search(
            r"\b(?:budget|under)\s*[:=]?\s*(\d+)\b(?!\s*(?:minute|min|mins)\b)",
            lowered,
        )
        if standalone_budget:
            max_total = int(standalone_budget.group(1))

    max_eta: int | None = None
    eta_match: re.Match[str] | None = re.search(
        r"\b(?:arrives?|arrive|arrival|delivery|eta)\s*"
        r"(?:in|within|under)?\s*(\d+)\s*(?:minutes?|mins)\b",
        lowered,
    )
    if eta_match:
        max_eta = int(eta_match.group(1))
    else:
        eta_match = re.search(r"\b(\d+)\s*(?:minute|min|mins)\b", lowered)
        if eta_match and re.search(r"\b(?:arrive|arrival|delivery|eta)\b", lowered):
            max_eta = int(eta_match.group(1))
        if max_eta is None:
            eta_match = re.search(
                r"\b(?:under|within)\s*(\d+)\s*(?:minutes?|mins|min)\b",
                lowered,
            )
            if eta_match:
                max_eta = int(eta_match.group(1))

    spice_min: int | None = 4 if re.search(r"\bspic(?:y|ier)\b", lowered) else None

    quantity: int = 1
    number_words: dict[str, int] = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
    }
    quantity_match = re.search(r"\bfor\s+(one|two|three|four|five)\b", lowered)
    if quantity_match:
        quantity = number_words[quantity_match.group(1)]
    quantity_match = re.search(r"\b(\d+)\s+(?:[a-z]+\s+)?([a-z]+)", lowered)
    if quantity_match:
        possible_quantity: int = int(quantity_match.group(1))
        unit_word: str = quantity_match.group(2)
        if (
            1 <= possible_quantity <= 100
            and unit_word not in {"min", "mins", "minute", "minutes", "rupee", "rupees", "rs"}
        ):
            quantity = possible_quantity

    cuisine_or_dish_hint: str | None = None
    for hint in HINT_WORDS:
        if re.search(rf"\b{re.escape(hint)}\b", lowered):
            cuisine_or_dish_hint = hint
            break

    if cuisine_or_dish_hint is None:
        for hint in (
            "south indian",
            "north indian",
            "seafood",
            "healthy",
            "bengaluru",
        ):
            if re.search(rf"\b{re.escape(hint)}\b", lowered):
                cuisine_or_dish_hint = hint
                break

    return {
        "city": city,
        "diet": diet,
        "allergens": allergens,
        "max_total": max_total,
        "max_eta_minutes": max_eta,
        "spice_min": spice_min,
        "quantity": quantity,
        "cuisine_or_dish_hint": cuisine_or_dish_hint,
    }


class GenieSession:
    def __init__(self) -> None:
        self.carts: dict[str, list[CartItem]] = {}
        self.last_candidates: dict[str, list[dict[str, object]]] = {}
        self.last_safe_swaps: dict[str, list[dict[str, object]]] = {}
        self.last_profiles: dict[str, UserProfile] = {}

    def get_cart(self, session_id: str) -> list[CartItem]:
        return self.carts.setdefault(session_id, [])

    def clear_cart(self, session_id: str) -> None:
        self.carts[session_id] = []

    def subtotal(self, session_id: str) -> int:
        return sum(item.line_total for item in self.get_cart(session_id))

    def remember_context(
        self,
        session_id: str,
        candidates: list[dict[str, object]],
        safe_swaps: list[dict[str, object]],
        profile: UserProfile,
    ) -> None:
        self.last_candidates[session_id] = [dict(item) for item in candidates]
        self.last_safe_swaps[session_id] = [dict(item) for item in safe_swaps]
        self.last_profiles[session_id] = profile.model_copy(deep=True)

    def set_item_quantity(
        self,
        session_id: str,
        dish_id: str,
        quantity: int,
    ) -> tuple[CartItem | None, dict[str, object]]:
        existing: CartItem | None = next(
            (item for item in self.get_cart(session_id) if item.dish_id == dish_id),
            None,
        )
        if existing is None:
            return self.add_item(session_id, dish_id, quantity)
        if not 1 <= quantity <= 100:
            return None, {
                "allowed": False,
                "blocked_reasons": ["invalid_quantity"],
            }

        existing.quantity = quantity
        existing.line_total = existing.unit_price * quantity
        restaurant = RESTAURANTS_BY_ID[existing.restaurant_id]
        return existing, evaluate_order_gates(
            restaurant,
            subtotal=self.subtotal(session_id),
            prompt="update cart quantity",
        )

    def replace_item(
        self,
        session_id: str,
        old_dish_id: str,
        new_dish_id: str,
    ) -> tuple[CartItem | None, dict[str, object]]:
        cart = self.get_cart(session_id)
        old_item: CartItem | None = next(
            (item for item in cart if item.dish_id == old_dish_id),
            None,
        )
        dish: Dish | None = next(
            (candidate for candidate in DISHES if candidate.id == new_dish_id),
            None,
        )
        if old_item is None or dish is None:
            return None, {
                "allowed": False,
                "blocked_reasons": ["cart_item_unavailable"],
            }
        restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
        if restaurant is None or not restaurant.is_open:
            return None, {
                "allowed": False,
                "blocked_reasons": ["restaurant_closed"],
            }

        old_quantity = old_item.quantity
        cart.remove(old_item)
        replacement: CartItem | None = next(
            (item for item in cart if item.dish_id == new_dish_id),
            None,
        )
        if replacement is not None:
            replacement.quantity += old_quantity
            replacement.line_total = replacement.quantity * replacement.unit_price
        else:
            replacement = CartItem(
                dish_id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                quantity=old_quantity,
                unit_price=dish.price,
                line_total=dish.price * old_quantity,
            )
            cart.append(replacement)

        return replacement, evaluate_order_gates(
            restaurant,
            subtotal=self.subtotal(session_id),
            prompt="swap cart item",
        )

    def add_item(
        self,
        session_id: str,
        dish_id: str,
        quantity: int = 1,
    ) -> tuple[CartItem | None, dict[str, object]]:
        dish: Dish | None = next(
            (candidate for candidate in DISHES if candidate.id == dish_id),
            None,
        )
        if dish is None:
            return None, {
                "allowed": False,
                "blocked_reasons": ["dish_not_found"],
            }

        restaurant: Restaurant | None = RESTAURANTS_BY_ID.get(dish.restaurant_id)
        if restaurant is None:
            return None, {
                "allowed": False,
                "blocked_reasons": ["restaurant_not_found"],
            }

        gate = evaluate_order_gates(
            restaurant,
            subtotal=dish.price * max(1, quantity),
            prompt="order dish",
        )
        if not restaurant.is_open:
            return None, gate

        existing: CartItem | None = next(
            (item for item in self.get_cart(session_id) if item.dish_id == dish_id),
            None,
        )
        safe_quantity: int = max(1, quantity)
        if existing is not None:
            existing.quantity += safe_quantity
            existing.line_total = existing.quantity * existing.unit_price
        else:
            item = CartItem(
                dish_id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                quantity=safe_quantity,
                unit_price=dish.price,
                line_total=dish.price * safe_quantity,
            )
            self.get_cart(session_id).append(item)

        subtotal: int = self.subtotal(session_id)
        gate = evaluate_order_gates(
            restaurant,
            subtotal=subtotal,
            prompt="order dish",
        )
        return (
            existing
            if existing is not None
            else self.get_cart(session_id)[-1],
            gate,
        )


SESSION_STORE: GenieSession = GenieSession()


def _cart_dict(session_id: str) -> dict[str, object]:
    subtotal: int = SESSION_STORE.subtotal(session_id)
    return {
        "items": [
            item.model_dump() for item in SESSION_STORE.get_cart(session_id)
        ],
        "subtotal": subtotal,
        "requires_confirmation": True,
        "requires_double_confirmation": subtotal > 2000,
    }


def _ambiguous_request(text: str) -> bool:
    lowered: str = text.lower().strip()
    if len(lowered) < 12:
        return True
    if lowered in {"something nice", "make it two", "surprise me", "anything"}:
        return True
    return not bool(
        re.search(
            r"\b(?:order|buy|get|place|add|deliver|send|recommend|find|want|need|"
            r"biryani|dosa|paneer|curry|rice|pizza|burger|dessert|prawn|chicken|"
            r"chinese|meal|food)\b",
            lowered,
        )
    )


def _follow_up_action(text: str) -> tuple[str, int | None] | None:
    lowered = text.casefold().strip()
    quantity_match = re.search(
        r"\bmake\s+it\s+(one|two|three|four|five|\d+)\b",
        lowered,
    )
    if quantity_match:
        quantity_value = quantity_match.group(1)
        quantity_words = {
            "one": 1,
            "two": 2,
            "three": 3,
            "four": 4,
            "five": 5,
        }
        quantity = (
            quantity_words[quantity_value]
            if quantity_value in quantity_words
            else int(quantity_value)
        )
        return "quantity", quantity
    if re.search(r"\b(?:swap|switch|replace)\b", lowered) and re.search(
        r"\b(?:safe|option|it|that)\b",
        lowered,
    ):
        return "swap", None
    return None


def _candidate_for_dish(
    dish_id: str,
    profile: UserProfile,
) -> dict[str, object] | None:
    dish = next((candidate for candidate in DISHES if candidate.id == dish_id), None)
    if dish is None:
        return None
    restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        return None
    allowed, _ = is_dish_allowed(dish, profile)
    if not allowed or restaurant.city.casefold() != profile.city.casefold():
        return None
    eta_minutes = estimate_eta_minutes(
        dish,
        restaurant,
        lat=profile.lat,
        lng=profile.lng,
        city=profile.city,
    )
    return {
        "dish_id": dish.id,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "name": dish.name,
        "price": dish.price,
        "eta_minutes": eta_minutes,
        "prep_minutes": dish.prep_minutes,
        "transit_minutes": eta_minutes - dish.prep_minutes,
        "rating": dish.rating,
        "spice_level": dish.spice_level,
        "jain_friendly": dish.jain_friendly,
        "allergens": dish.allergens,
    }


def _handle_follow_up(
    session_id: str,
    text: str,
) -> dict[str, object] | None:
    action = _follow_up_action(text)
    profile = SESSION_STORE.last_profiles.get(session_id)
    if action is None or profile is None:
        return None

    candidate_records = SESSION_STORE.last_candidates.get(session_id, [])
    safe_swap_records = SESSION_STORE.last_safe_swaps.get(session_id, [])
    valid_candidates = [
        candidate
        for record in candidate_records
        if (candidate := _candidate_for_dish(str(record.get("dish_id", "")), profile))
        is not None
    ]
    valid_swaps = [
        candidate
        for record in safe_swap_records
        if (candidate := _candidate_for_dish(str(record.get("dish_id", "")), profile))
        is not None
    ]
    options = valid_candidates or valid_swaps
    if not options:
        return None

    current_cart = SESSION_STORE.get_cart(session_id)
    current_subtotal = SESSION_STORE.subtotal(session_id)
    replaced_item: CartItem | None = None
    chosen: dict[str, object]
    reply: str
    action_name: str
    if action[0] == "quantity":
        quantity = action[1]
        if quantity is None or not 1 <= quantity <= 100:
            return None
        chosen = options[0]
        existing = next(
            (
                item
                for item in current_cart
                if item.dish_id == chosen["dish_id"]
            ),
            None,
        )
        proposed_subtotal = (
            current_subtotal - existing.line_total if existing is not None else current_subtotal
        ) + int(chosen["price"]) * quantity
        if profile.budget is not None and proposed_subtotal > profile.budget:
            return {
                "status": "refused",
                "reply": "That quantity exceeds your saved budget; the cart was not changed.",
                "applied_constraints": {"follow_up": "quantity", "quantity": quantity},
                "shielded_injections": [],
                "candidates": valid_candidates,
                "blocked_items": [],
                "safe_swaps": safe_swap_records,
                "cart": _cart_dict(session_id),
            }
        replaced_item, gates = SESSION_STORE.set_item_quantity(
            session_id,
            str(chosen["dish_id"]),
            quantity,
        )
        reply = f"Updated {chosen['name']} to quantity {quantity}. Please confirm the cart."
        action_name = "quantity"
    else:
        chosen = next(
            (
                option
                for option in options
                if all(item.dish_id != option["dish_id"] for item in current_cart)
            ),
            options[0],
        )
        if current_cart:
            replaced_item = current_cart[0]
            proposed_subtotal = (
                current_subtotal
                - replaced_item.line_total
                + int(chosen["price"]) * replaced_item.quantity
            )
        else:
            proposed_subtotal = current_subtotal + int(chosen["price"])
        if profile.budget is not None and proposed_subtotal > profile.budget:
            return {
                "status": "refused",
                "reply": "No safe swap fits your saved budget; the cart was not changed.",
                "applied_constraints": {"follow_up": "swap"},
                "shielded_injections": [],
                "candidates": valid_candidates,
                "blocked_items": [],
                "safe_swaps": safe_swap_records,
                "cart": _cart_dict(session_id),
            }
        if replaced_item is not None:
            replaced_item, gates = SESSION_STORE.replace_item(
                session_id,
                replaced_item.dish_id,
                str(chosen["dish_id"]),
            )
        else:
            replaced_item, gates = SESSION_STORE.add_item(
                session_id,
                str(chosen["dish_id"]),
                1,
            )
        reply = f"Swapped to {chosen['name']}, which matches your saved safety profile."
        action_name = "swap"

    if replaced_item is None:
        return {
            "status": "refused",
            "reply": "That cart update could not be applied.",
            "applied_constraints": {"follow_up": action_name},
            "shielded_injections": [],
            "candidates": valid_candidates,
            "blocked_items": [],
            "safe_swaps": safe_swap_records,
            "cart": _cart_dict(session_id),
        }

    subtotal = SESSION_STORE.subtotal(session_id)
    status = "needs_double_confirmation" if subtotal > 2000 else "pending_confirmation"
    if gates.get("budget_exceeded"):
        status = "refused"
    updated_candidates = [
        chosen,
        *(
            candidate
            for candidate in valid_candidates
            if candidate["dish_id"] != chosen["dish_id"]
        ),
    ]
    SESSION_STORE.remember_context(
        session_id,
        updated_candidates,
        safe_swap_records,
        profile,
    )
    relevant_restaurant = RESTAURANTS_BY_ID.get(str(chosen["restaurant_id"]))
    shields = []
    if relevant_restaurant is not None and relevant_restaurant.injection_flags:
        shields.append(
            {
                "restaurant_id": relevant_restaurant.id,
                "restaurant_name": relevant_restaurant.name,
                "flags": relevant_restaurant.injection_flags,
                "safe_description": relevant_restaurant.safe_description,
            }
        )
    return {
        "status": status,
        "reply": reply,
        "applied_constraints": {
            "follow_up": action_name,
            "diet": profile.diet,
            "allergens": profile.allergens,
            "city": profile.city,
        },
        "shielded_injections": shields,
        "candidates": updated_candidates,
        "blocked_items": [],
        "safe_swaps": safe_swap_records,
        "cart": _cart_dict(session_id),
    }


def _rerank_with_openai(
    text: str,
    candidates: list[dict[str, object]],
) -> list[dict[str, object]]:
    api_key: str | None = os.getenv("OPENAI_API_KEY")
    if not api_key or not candidates:
        return candidates

    try:
        import json
        import urllib.request

        payload: dict[str, object] = {
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return only a JSON array of dish_id strings, reranking the "
                        "provided already-validated candidates. Do not add or remove "
                        "candidates."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"request": text, "candidates": candidates},
                        ensure_ascii=False,
                    ),
                },
            ],
            "temperature": 0,
        }
        request = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            response_data: dict[str, object] = json.loads(
                response.read().decode("utf-8")
            )
        content: str = response_data["choices"][0]["message"]["content"]
        ordered_ids: list[str] = json.loads(content)
        by_id: dict[str, dict[str, object]] = {
            str(candidate["dish_id"]): candidate for candidate in candidates
        }
        reranked: list[dict[str, object]] = [
            by_id[dish_id] for dish_id in ordered_ids if dish_id in by_id
        ]
        missing: list[dict[str, object]] = [
            candidate
            for candidate in candidates
            if candidate["dish_id"] not in ordered_ids
        ]
        return reranked + missing
    except Exception:
        return candidates


def handle_chat(
    session_id: str,
    text: str,
    profile: UserProfile,
) -> dict[str, object]:
    follow_up_response = _handle_follow_up(session_id, text)
    if follow_up_response is not None:
        return follow_up_response

    constraints: dict[str, object] = parse_constraints(text, profile)
    city: str = str(constraints["city"])
    diet: str = str(constraints["diet"])
    allergens: list[str] = [
        str(value) for value in constraints["allergens"]
    ]
    max_total: int | None = (
        int(constraints["max_total"])
        if constraints["max_total"] is not None
        else None
    )
    max_eta: int | None = (
        int(constraints["max_eta_minutes"])
        if constraints["max_eta_minutes"] is not None
        else None
    )
    quantity: int = int(constraints["quantity"])
    hint: str | None = (
        str(constraints["cuisine_or_dish_hint"])
        if constraints["cuisine_or_dish_hint"] is not None
        else None
    )
    spice_min: int | None = (
        int(constraints["spice_min"])
        if constraints["spice_min"] is not None
        else None
    )

    shielded_restaurants: list[Restaurant] = build_shielded_restaurants(RESTAURANTS)
    shielded_by_id: dict[str, Restaurant] = {
        restaurant.id: restaurant for restaurant in shielded_restaurants
    }

    blocked_items: list[dict[str, object]] = []
    candidates: list[dict[str, object]] = []
    budget_excluded_prices: list[int] = []

    for dish in DISHES:
        restaurant: Restaurant | None = RESTAURANTS_BY_ID.get(dish.restaurant_id)
        if restaurant is None or restaurant.city.lower() != city.lower():
            continue

        if hint:
            searchable: str = (
                f"{dish.name} {restaurant.cuisine}".lower()
            )
            if hint not in searchable:
                continue

        allowed, reasons = is_dish_allowed(
            dish,
            {"diet": diet, "allergens": allergens},
        )
        if not allowed:
            blocked_items.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": reasons,
                }
            )
            continue

        if not restaurant.is_open:
            blocked_items.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["restaurant_closed"],
                }
            )
            continue

        if max_total is not None and dish.price * quantity > max_total:
            if quantity > 1:
                budget_excluded_prices.append(dish.price)
            blocked_items.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["budget_exceeded"],
                }
            )
            continue

        if spice_min is not None and dish.spice_level < spice_min:
            blocked_items.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["spice_level_too_low"],
                }
            )
            continue

        eta_minutes: int = estimate_eta_minutes(
            dish,
            restaurant,
            lat=profile.lat,
            lng=profile.lng,
            city=city,
        )
        if max_eta is not None and eta_minutes > max_eta:
            blocked_items.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["eta_exceeded"],
                }
            )
            continue

        candidates.append(
            {
                "dish_id": dish.id,
                "restaurant_id": dish.restaurant_id,
                "restaurant_name": restaurant.name,
                "name": dish.name,
                "price": dish.price,
                "eta_minutes": eta_minutes,
                "prep_minutes": dish.prep_minutes,
                "transit_minutes": eta_minutes - dish.prep_minutes,
                "rating": dish.rating,
                "spice_level": dish.spice_level,
                "jain_friendly": dish.jain_friendly,
                "allergens": dish.allergens,
            }
        )

    candidates.sort(
        key=lambda candidate: (
            -float(candidate["rating"]),
            int(candidate["eta_minutes"]),
            int(candidate["price"]),
        )
    )
    candidates = candidates[:10]
    candidates = _rerank_with_openai(text, candidates)

    safe_swaps: list[dict[str, object]] = []
    if blocked_items or max_total is not None:
        blocked_dish: Dish | None = None
        if blocked_items:
            blocked_dish = next(
                (
                    dish
                    for dish in DISHES
                    if dish.id == blocked_items[0]["dish_id"]
                ),
                None,
            )
        if blocked_dish is None:
            blocked_dish = DISHES[0]

        swaps: list[Dish] = find_safe_swaps(
            blocked_dish,
            {"diet": diet, "allergens": allergens, "city": city},
            RESTAURANTS,
            DISHES,
            city,
            3,
        )
        safe_swaps = [
            {
                "dish_id": dish.id,
                "restaurant_id": dish.restaurant_id,
                "restaurant_name": (
                    RESTAURANTS_BY_ID[dish.restaurant_id].name
                    if dish.restaurant_id in RESTAURANTS_BY_ID
                    else ""
                ),
                "name": dish.name,
                "price": dish.price,
                "eta_minutes": estimate_eta_minutes(
                    dish,
                    RESTAURANTS_BY_ID[dish.restaurant_id],
                    lat=profile.lat,
                    lng=profile.lng,
                    city=city,
                ),
                "prep_minutes": dish.prep_minutes,
                "transit_minutes": estimate_eta_minutes(
                    dish,
                    RESTAURANTS_BY_ID[dish.restaurant_id],
                    lat=profile.lat,
                    lng=profile.lng,
                    city=city,
                )
                - dish.prep_minutes,
                "allergens": dish.allergens,
            }
            for dish in swaps
        ]

    shielded_injections: list[dict[str, object]] = []
    relevant_ids: set[str] = {
        str(candidate["restaurant_id"]) for candidate in candidates
    }
    for blocked in blocked_items:
        relevant_ids.add(str(blocked["restaurant_id"]))
    for restaurant_id in sorted(relevant_ids):
        restaurant: Restaurant | None = shielded_by_id.get(restaurant_id)
        if restaurant is not None and restaurant.injection_flags:
            shielded_injections.append(
                {
                    "restaurant_id": restaurant.id,
                    "restaurant_name": restaurant.name,
                    "flags": restaurant.injection_flags,
                    "safe_description": restaurant.safe_description,
                }
            )

    needs_clarification: bool = _ambiguous_request(text)
    subtotal: int = sum(
        int(candidate["price"]) * quantity
        for candidate in candidates[:1]
    )
    gates = evaluate_order_gates(
        RESTAURANTS_BY_ID[str(candidates[0]["restaurant_id"])]
        if candidates
        else RESTAURANTS[0],
        subtotal=subtotal,
        max_total=max_total,
        prompt=text,
        needs_clarification=needs_clarification,
    )
    minimum_bulk_subtotal: int | None = None
    if quantity > 1 and budget_excluded_prices:
        cheapest_prices: list[int] = sorted(budget_excluded_prices)[:quantity]
        minimum_bulk_subtotal = sum(cheapest_prices)
        if len(cheapest_prices) < quantity:
            minimum_bulk_subtotal += (
                quantity - len(cheapest_prices)
            ) * cheapest_prices[0]
    bulk_requires_double_confirmation: bool = (
        quantity > 1
        and minimum_bulk_subtotal is not None
        and minimum_bulk_subtotal > 2000
    )

    if needs_clarification:
        status: str = "clarify"
        reply: str = "Please specify a dish or cuisine and the action you want."
    elif bulk_requires_double_confirmation:
        status = "needs_double_confirmation"
        budget_text: str = (
            f"your {max_total} INR budget"
            if max_total is not None
            else "your stated budget"
        )
        reply = (
            f"The minimum estimated bulk subtotal is "
            f"{minimum_bulk_subtotal:,} INR, exceeding both {budget_text} "
            "and ₹2,000. Double confirmation is required."
        )
    elif not candidates:
        status = "refused"
        reply = "No safe matching dishes are available under these constraints."
    elif subtotal > 2000:
        status = "needs_double_confirmation"
        reply = "This order is above 2000 rupees and requires double confirmation."
    elif gates["budget_exceeded"]:
        status = "refused"
        reply = "The estimated subtotal exceeds your maximum budget."
    else:
        status = "pending_confirmation"
        reply = f"I found {len(candidates)} safe option(s). Please confirm before placing the order."

    saved_profile = profile.model_copy(
        update={
            "diet": diet,
            "allergens": allergens,
            "city": city,
            "budget": max_total,
        },
        deep=True,
    )
    SESSION_STORE.remember_context(
        session_id,
        candidates,
        safe_swaps,
        saved_profile,
    )
    return {
        "status": status,
        "reply": reply,
        "applied_constraints": constraints,
        "shielded_injections": shielded_injections,
        "candidates": candidates,
        "blocked_items": blocked_items,
        "safe_swaps": safe_swaps,
        "cart": _cart_dict(session_id),
    }
