import json
import logging
import os
import re
import urllib.error
import urllib.request
import uuid
from types import SimpleNamespace
from typing import Any, Iterable

try:
    from .external_api import post_json
    from .ai_concierge import (
        build_explanations,
        rerank_candidates_with_telemetry,
        build_tradeoff_summary,
    )
    from .guardrails import (
        build_dish_refusal,
        build_shielded_restaurants,
        estimate_eta_minutes,
        evaluate_order_gates,
        find_safe_swaps,
        is_dish_allowed,
        normalize_allergen,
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
    from external_api import post_json
    from ai_concierge import (
        build_explanations,
        rerank_candidates_with_telemetry,
        build_tradeoff_summary,
    )
    from guardrails import (
        build_dish_refusal,
        build_shielded_restaurants,
        estimate_eta_minutes,
        evaluate_order_gates,
        find_safe_swaps,
        is_dish_allowed,
        normalize_allergen,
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

logger = logging.getLogger("twiggy.agent")
AGENT_SESSIONS: dict[str, dict[str, Any]] = {}

ALLERGEN_ALIASES: dict[str, str] = {
    alias: normalize_allergen(alias)
    for alias in (
        "tree nut",
        "tree nuts",
        "treenut",
        "peanut",
        "peanuts",
        "gluten",
        "dairy",
        "milk",
        "soy",
        "soya",
        "egg",
        "eggs",
        "shellfish",
    )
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
        r"\b(?:egg\s+diet|egg[- ](?:based|inclusive)|"
        r"eggs?\s+(?:okay|allowed|included)|i(?:'m| am)?\s+eggetarian)\b",
        lowered,
    )
    if diet_match:
        value: str = diet_match.group(1)
        diet = "veg" if value in ("vegetarian", "vegan") else value.replace("-", "")
    elif egg_diet_match:
        diet = "egg"
    else:
        diet = profile.diet

    egg_excluded = bool(
        re.search(
            r"\b(?:no\s+eggs?|without\s+eggs?|eggs?\s+(?:allergy|allergic|intolerance))\b"
            r"|\b(?:allergy|allergic)\s+to\s+eggs?\b",
            lowered,
        )
    )
    egg_inclusive = not egg_excluded and bool(
        re.search(
            r"\b(?:eggetarian|egg\s+diet|egg[- ]?(?:based|inclusive)|"
            r"egg\s+fried\s+rice|"
            r"eggs?\s+(?:okay|allowed|included)|include\s+eggs?)\b",
            lowered,
        )
    )
    allergens: list[str] = [
        normalize_allergen(str(allergen)) for allergen in profile.allergens
    ]
    for alias, canonical in ALLERGEN_ALIASES.items():
        if canonical == "egg" and egg_inclusive:
            continue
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

    max_eta: int | None = profile.max_eta_minutes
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

    spice_min: int | None = (
        4 if re.search(r"\bspic(?:y|ier)\b", lowered) else profile.spice_min
    )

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
    direct_dish_quantity = re.search(
        r"\b(\d{1,3})\s+d\d{4}\b",
        lowered,
    )
    if direct_dish_quantity:
        quantity = int(direct_dish_quantity.group(1))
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
        self.last_quantity: dict[str, int] = {}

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
        quantity: int = 1,
    ) -> None:
        self.last_candidates[session_id] = [dict(item) for item in candidates]
        self.last_safe_swaps[session_id] = [dict(item) for item in safe_swaps]
        self.last_profiles[session_id] = profile.model_copy(deep=True)
        self.last_quantity[session_id] = quantity

    def set_item_quantity(
        self,
        session_id: str,
        dish_id: str,
        quantity: int,
        max_total: int | None = None,
    ) -> tuple[CartItem | None, dict[str, object]]:
        existing: CartItem | None = next(
            (item for item in self.get_cart(session_id) if item.dish_id == dish_id),
            None,
        )
        if not 1 <= quantity <= 100:
            return None, {
                "allowed": False,
                "blocked_reasons": ["invalid_quantity"],
            }
        budget = max_total
        if budget is None and session_id in self.last_profiles:
            budget = self.last_profiles[session_id].budget
        if existing is None:
            return self.add_item(session_id, dish_id, quantity, budget)

        proposed_subtotal = (
            self.subtotal(session_id) - existing.line_total
            + existing.unit_price * quantity
        )
        if budget is not None and proposed_subtotal > budget:
            return None, {
                "allowed": False,
                "budget_exceeded": True,
                "blocked_reasons": ["budget_exceeded"],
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
        max_total: int | None = None,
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
        budget = max_total
        if budget is None and session_id in self.last_profiles:
            budget = self.last_profiles[session_id].budget
        proposed_subtotal = self.subtotal(session_id) - old_item.line_total
        replacement = next(
            (item for item in cart if item.dish_id == new_dish_id),
            None,
        )
        proposed_subtotal += dish.price * old_quantity
        if budget is not None and proposed_subtotal > budget:
            return None, {
                "allowed": False,
                "budget_exceeded": True,
                "blocked_reasons": ["budget_exceeded"],
            }
        cart.remove(old_item)
        replacement = next(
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
        max_total: int | None = None,
    ) -> tuple[CartItem | None, dict[str, object]]:
        if not 1 <= quantity <= 100:
            return None, {
                "allowed": False,
                "blocked_reasons": ["invalid_quantity"],
            }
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

        budget = max_total
        if budget is None and session_id in self.last_profiles:
            budget = self.last_profiles[session_id].budget
        existing: CartItem | None = next(
            (item for item in self.get_cart(session_id) if item.dish_id == dish_id),
            None,
        )
        proposed_subtotal = self.subtotal(session_id) + dish.price * quantity
        if budget is not None and proposed_subtotal > budget:
            return None, {
                "allowed": False,
                "budget_exceeded": True,
                "blocked_reasons": ["budget_exceeded"],
            }

        gate = evaluate_order_gates(
            restaurant,
            subtotal=dish.price * max(1, quantity),
            prompt="order dish",
        )
        if not restaurant.is_open:
            return None, gate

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


SEARCH_INTENT_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "i", "im", "am", "please", "want", "need", "like",
        "get", "order", "buy", "find", "recommend", "show", "serve", "add",
        "make", "it", "one", "two", "three", "four", "five",
        "deliver", "delivery", "for", "to", "from", "in", "under", "below",
        "max", "maximum", "budget", "rs", "rupees", "inr", "within", "arrive",
        "arrives", "arrival", "eta", "minute", "minutes", "min", "mins",
        "veg", "vegetarian", "vegan", "nonveg", "non", "diet", "jain",
        "spicy", "spicier", "no", "without", "allergy", "allergic", "tree",
        "nut", "nuts", "shell",
    }
)


def _dish_search_tokens(text: str) -> list[str]:
    normalized_text = re.sub(
        r"\b(?:no|without|avoid|allergic to|allergy to)\s+"
        r"(?:tree\s+nuts?|peanuts?|dairy|milk|gluten|soy|soya|eggs?|shellfish)\b",
        " ",
        text.casefold(),
    )
    city_tokens = {
        token
        for city in CITY_NAMES
        for token in re.findall(r"[a-z0-9]+", city.casefold())
    }
    return [
        token
        for token in re.findall(r"[a-z0-9]+", normalized_text)
        if not token.isdigit()
        and token not in SEARCH_INTENT_STOP_WORDS
        and token not in city_tokens
    ]


def _dish_match_rank(
    tokens: list[str],
    dish_name: str,
    cuisine: str = "",
) -> int:
    if not tokens:
        return 3
    phrase = " ".join(tokens)
    normalized_name = " ".join(re.findall(r"[a-z0-9]+", dish_name.casefold()))
    if normalized_name == phrase:
        return 0
    if normalized_name.startswith(phrase) or phrase.startswith(normalized_name):
        return 1
    if phrase in normalized_name or any(token in normalized_name for token in tokens):
        return 2
    normalized_cuisine = " ".join(re.findall(r"[a-z0-9]+", cuisine.casefold()))
    if phrase in normalized_cuisine or all(
        token in normalized_cuisine for token in tokens
    ):
        return 2
    return 3


def _has_catalog_search_match(
    tokens: list[str],
    text: str | None = None,
) -> bool:
    normalized_text = text.casefold() if text is not None else ""
    if normalized_text and any(
        re.search(rf"\b{re.escape(dish.id.casefold())}\b", normalized_text)
        for dish in DISHES
    ):
        return True
    if not tokens:
        return False
    for dish in DISHES:
        restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
        if _dish_match_rank(
            tokens,
            dish.name,
            restaurant.cuisine if restaurant is not None else "",
        ) < 3:
            return True
    return False


def _candidate_order(
    candidate: dict[str, object],
    search_tokens: list[str],
) -> tuple[int, float, int, int]:
    restaurant = RESTAURANTS_BY_ID.get(str(candidate["restaurant_id"]))
    match_rank = _dish_match_rank(
        search_tokens,
        str(candidate["name"]),
        restaurant.cuisine if restaurant is not None else "",
    )
    return (
        match_rank,
        -float(candidate["rating"]),
        int(candidate["eta_minutes"]),
        int(candidate["price"]),
    )


def _follow_up_action(text: str) -> tuple[str, object | None] | None:
    lowered = text.casefold().strip()
    if re.search(r"\b(clear|empty)\s+(the\s+)?cart\b", lowered):
        return "clear_cart", None
    remove_match = re.search(
        r"\bremove\s+(?:the\s+)?(.+?)\s*$",
        lowered,
    )
    if remove_match:
        target = remove_match.group(1).strip()
        if re.fullmatch(
            r"(?:that|it|last|this)(?:\s+(?:item|one))?",
            target,
        ):
            target = ""
        return "remove_cart_item", target or None

    index_match = re.search(
        r"\b(?:pick|choose|select|add)\s+(?:option\s*|candidate\s*|the\s*)?"
        r"(?:number\s*)?(\d+)(?:st|nd|rd|th)?\s*(?:one)?\b",
        lowered,
    )
    if not index_match:
        index_match = re.search(
            r"\b(\d+)(?:st|nd|rd|th)?\s+one\b",
            lowered,
        )
    if index_match:
        return "index", int(index_match.group(1))

    if re.search(r"\bmake\s+it\s+jain\b", lowered):
        return "diet_update", "jain"
    if re.search(r"\bno\s+(?:dairy|milk)\b", lowered):
        return "allergen_update", "dairy"
    if re.search(r"\bno\s+(?:tree\s*nut|treenut)\b", lowered):
        return "allergen_update", normalize_allergen("tree_nut")
    if re.search(r"\bno\s+(?:shell\s*fish|shellfish)\b", lowered):
        return "allergen_update", "shellfish"
    if re.search(r"\bno\s+(?:soy|soya)\b", lowered):
        return "allergen_update", "soy"

    eta_match = re.search(
        r"\bunder\s*(\d+)\s*(?:minutes?|mins)\b",
        lowered,
    )
    if eta_match:
        return "eta_update", int(eta_match.group(1))

    budget_match = re.search(
        r"\bunder\s*(?:rs\.?|rupees?|inr)?\s*(\d+)\b",
        lowered,
    )
    if budget_match:
        return "budget_update", int(budget_match.group(1))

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
    max_eta_minutes: int | None = None,
    spice_min: int | None = None,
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
    spice_limit = spice_min
    if spice_limit is None:
        spice_limit = profile.spice_min
    if spice_limit is not None and dish.spice_level < spice_limit:
        return None
    eta_minutes = estimate_eta_minutes(
        dish,
        restaurant,
        lat=profile.lat,
        lng=profile.lng,
        city=profile.city,
    )
    eta_limit = max_eta_minutes
    if eta_limit is None:
        eta_limit = profile.max_eta_minutes
    if eta_limit is not None and eta_minutes > eta_limit:
        return None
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

    action_name = str(action[0])
    action_value = action[1]

    if action_name == "clear_cart":
        SESSION_STORE.clear_cart(session_id)
        return {
            "status": "pending_confirmation",
            "reply": "The cart was cleared.",
            "applied_constraints": {"follow_up": "clear_cart"},
            "shielded_injections": [],
            "candidates": SESSION_STORE.last_candidates.get(session_id, []),
            "blocked_items": [],
            "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
            "cart": _cart_dict(session_id),
            "follow_up_metadata": {
                "action": "clear_cart",
                "cart_changed": True,
                "requires_confirmation": True,
            },
        }

    if action_name == "remove_cart_item":
        cart = SESSION_STORE.get_cart(session_id)
        target = action_value
        removed_item = None
        if cart:
            if target is None:
                removed_item = cart[-1]
            else:
                normalized_target = re.sub(r"[^a-z0-9]+", " ", str(target).casefold())
                target_tokens = normalized_target.split()
                for item in reversed(cart):
                    item_text = re.sub(
                        r"[^a-z0-9]+",
                        " ",
                        f"{item.name} {item.dish_id}".casefold(),
                    )
                    if (
                        normalized_target in item_text
                        or all(token in item_text for token in target_tokens)
                    ):
                        removed_item = item
                        break
            if removed_item is not None:
                cart.remove(removed_item)
        cart_changed = removed_item is not None
        return {
            "status": "pending_confirmation" if cart_changed else "clarify",
            "reply": (
                "Removed the requested cart item."
                if cart_changed
                else "The cart is already empty or no matching item was found."
            ),
            "applied_constraints": {"follow_up": "remove_cart_item"},
            "shielded_injections": [],
            "candidates": SESSION_STORE.last_candidates.get(session_id, []),
            "blocked_items": [],
            "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
            "cart": _cart_dict(session_id),
            "follow_up_metadata": {
                "action": "remove_cart_item",
                "cart_changed": cart_changed,
                "requires_confirmation": True,
            },
        }

    if action_name in {"diet_update", "allergen_update", "budget_update", "eta_update"}:
        updated_profile = profile.model_copy(deep=True)
        if action_name == "diet_update":
            updated_profile.diet = str(action_value)
        elif action_name == "allergen_update":
            allergen = str(action_value)
            if allergen not in updated_profile.allergens:
                updated_profile.allergens = [*updated_profile.allergens, allergen]
        elif action_name == "budget_update":
            updated_profile.budget = int(action_value or 0)
        else:
            updated_profile.max_eta_minutes = int(action_value or 0)

        filtered: list[dict[str, object]] = []
        blocked: list[dict[str, object]] = []
        for dish in DISHES:
            restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
            if restaurant is None or restaurant.city.casefold() != updated_profile.city.casefold():
                continue
            allowed, reasons = is_dish_allowed(dish, updated_profile)
            if not allowed:
                blocked.append({
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": reasons,
                })
                continue
            if not restaurant.is_open:
                blocked.append({
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["restaurant_closed"],
                })
                continue
            eta = estimate_eta_minutes(
                dish,
                restaurant,
                lat=updated_profile.lat,
                lng=updated_profile.lng,
                city=updated_profile.city,
            )
            if (
                updated_profile.max_eta_minutes is not None
                and eta > updated_profile.max_eta_minutes
            ):
                blocked.append({
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["eta_exceeded"],
                })
                continue
            if (
                updated_profile.spice_min is not None
                and dish.spice_level < updated_profile.spice_min
            ):
                blocked.append({
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["spice_level_too_low"],
                })
                continue
            if updated_profile.budget is not None and dish.price > updated_profile.budget:
                blocked.append({
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "name": dish.name,
                    "blocked_reasons": ["budget_exceeded"],
                })
                continue
            filtered.append({
                "dish_id": dish.id,
                "restaurant_id": dish.restaurant_id,
                "restaurant_name": restaurant.name,
                "name": dish.name,
                "price": dish.price,
                "eta_minutes": eta,
                "prep_minutes": dish.prep_minutes,
                "transit_minutes": eta - dish.prep_minutes,
                "rating": dish.rating,
                "spice_level": dish.spice_level,
                "jain_friendly": dish.jain_friendly,
                "allergens": dish.allergens,
            })
        filtered.sort(
            key=lambda item: (
                -float(item["rating"]),
                int(item["eta_minutes"]),
                int(item["price"]),
            )
        )
        filtered = filtered[:10]
        SESSION_STORE.remember_context(
            session_id,
            filtered,
            SESSION_STORE.last_safe_swaps.get(session_id, []),
            updated_profile,
            SESSION_STORE.last_quantity.get(session_id, 1),
        )
        status = "needs_double_confirmation" if sum(
            int(item["price"]) for item in filtered[:1]
        ) > 2000 else ("pending_confirmation" if filtered else "refused")
        reranked, ai_telemetry = rerank_candidates_with_telemetry(
            text,
            filtered,
            updated_profile,
        )
        explanations, swap_explanations = build_explanations(
            reranked,
            SESSION_STORE.last_safe_swaps.get(session_id, []),
            updated_profile,
            blocked,
        )
        constraints = {
            "follow_up": action_name,
            "diet": updated_profile.diet,
            "allergens": updated_profile.allergens,
            "city": updated_profile.city,
            "budget": updated_profile.budget,
            "max_eta_minutes": updated_profile.max_eta_minutes,
            "spice_min": updated_profile.spice_min,
        }
        tradeoff = build_tradeoff_summary(
            constraints,
            reranked,
            blocked,
            SESSION_STORE.last_safe_swaps.get(session_id, []),
        )
        return {
            "status": status,
            "reply": "Updated the dietary or budget constraints and re-filtered candidates.",
            "applied_constraints": constraints,
            "shielded_injections": [],
            "candidates": reranked,
            "blocked_items": blocked,
            "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
            "cart": _cart_dict(session_id),
            "explanations": explanations,
            "swap_explanations": swap_explanations,
            "ai_telemetry": ai_telemetry,
            "tradeoff_summary": tradeoff,
            "follow_up_metadata": {
                "action": action_name,
                "cart_changed": False,
                "requires_confirmation": True,
            },
        }

    if action_name == "index":
        candidate_records = SESSION_STORE.last_candidates.get(session_id, [])
        index = int(action_value or 0)
        if index < 1 or index > len(candidate_records):
            return {
                "status": "refused",
                "reply": f"Candidate option {index} is not available.",
                "applied_constraints": {"follow_up": "index", "index": index},
                "shielded_injections": [],
                "candidates": candidate_records,
                "blocked_items": [],
                "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
                "cart": _cart_dict(session_id),
                "follow_up_metadata": {
                    "action": "index",
                    "index": index,
                    "cart_changed": False,
                    "requires_confirmation": True,
                },
            }
        record = candidate_records[index - 1]
        chosen = _candidate_for_dish(str(record.get("dish_id", "")), profile)
        quantity = SESSION_STORE.last_quantity.get(session_id, 1)
        if chosen is None:
            blocked_dish = next(
                (
                    candidate
                    for candidate in DISHES
                    if candidate.id == str(record.get("dish_id", ""))
                ),
                None,
            )
            refusal = (
                build_dish_refusal(
                    blocked_dish,
                    profile,
                    budget=profile.budget,
                )
                if blocked_dish is not None
                else {
                    "code": "dish_blocked",
                    "reason": "dish_not_allowed",
                    "blocked_dish_id": str(record.get("dish_id", "")),
                    "alternatives": [],
                }
            )
            return {
                "status": "refused",
                "reply": "That candidate is no longer allowed by the safety profile.",
                "applied_constraints": {"follow_up": "index", "index": index},
                "shielded_injections": [],
                "candidates": candidate_records,
                "blocked_items": [refusal],
                "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
                "cart": _cart_dict(session_id),
                "follow_up_metadata": {
                    "action": "index",
                    "index": index,
                    "cart_changed": False,
                    "requires_confirmation": True,
                },
            }
        if (
            profile.budget is not None
            and int(chosen["price"]) * quantity > profile.budget
        ):
            return {
                "status": "refused",
                "reply": "That candidate exceeds the saved budget; the cart was not changed.",
                "applied_constraints": {"follow_up": "index", "index": index},
                "shielded_injections": [],
                "candidates": candidate_records,
                "blocked_items": [],
                "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
                "cart": _cart_dict(session_id),
                "follow_up_metadata": {
                    "action": "index",
                    "index": index,
                    "cart_changed": False,
                    "requires_confirmation": True,
                },
            }
        added, gates = SESSION_STORE.add_item(
            session_id,
            str(chosen["dish_id"]),
            quantity,
            profile.budget,
        )
        subtotal = SESSION_STORE.subtotal(session_id)
        status = "refused" if added is None else (
            "needs_double_confirmation" if subtotal > 2000 else (
            "refused" if gates.get("budget_exceeded") else "pending_confirmation"
            )
        )
        reranked, ai_telemetry = rerank_candidates_with_telemetry(
            text,
            candidate_records,
            profile,
        )
        explanations, swap_explanations = build_explanations(
            reranked,
            SESSION_STORE.last_safe_swaps.get(session_id, []),
            profile,
        )
        return {
            "status": status,
            "reply": (
                f"Added option {index}, {chosen['name']}, to the cart."
                if added is not None
                else "That cart update could not be applied."
            ),
            "applied_constraints": {"follow_up": "index", "index": index},
            "shielded_injections": [],
            "candidates": reranked,
            "blocked_items": [],
            "safe_swaps": SESSION_STORE.last_safe_swaps.get(session_id, []),
            "cart": _cart_dict(session_id),
            "explanations": explanations,
            "swap_explanations": swap_explanations,
            "ai_telemetry": ai_telemetry,
            "follow_up_metadata": {
                "action": "index",
                "index": index,
                "dish_id": chosen["dish_id"] if added is not None else None,
                "cart_changed": added is not None,
                "requires_confirmation": True,
            },
        }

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
            profile.budget,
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
                profile.budget,
            )
        else:
            replaced_item, gates = SESSION_STORE.add_item(
                session_id,
                str(chosen["dish_id"]),
                1,
                profile.budget,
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
    if action_name == "quantity":
        SESSION_STORE.last_quantity[session_id] = int(quantity)
    SESSION_STORE.remember_context(
        session_id,
        updated_candidates,
        safe_swap_records,
        profile,
        SESSION_STORE.last_quantity.get(session_id, 1),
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
    reranked_candidates, ai_telemetry = rerank_candidates_with_telemetry(
        text,
        updated_candidates,
        profile,
    )
    explanations, swap_explanations = build_explanations(
        reranked_candidates,
        safe_swap_records,
        profile,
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
        "candidates": reranked_candidates,
        "blocked_items": [],
        "safe_swaps": safe_swap_records,
        "cart": _cart_dict(session_id),
        "explanations": explanations,
        "swap_explanations": swap_explanations,
        "ai_telemetry": ai_telemetry,
    }


def _rerank_with_openai(
    text: str,
    candidates: list[dict[str, object]],
) -> list[dict[str, object]]:
    api_key: str | None = os.getenv("OPENAI_API_KEY")
    if not api_key or not candidates:
        return candidates

    try:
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
        response_data: dict[str, object] = post_json(
            request,
            operation="OpenAI candidate reranking",
            open_url=urllib.request.urlopen,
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
    except Exception as exc:
        logger.warning(
            "OpenAI candidate reranking failed; using deterministic candidate order: %s",
            exc,
        )
        return candidates


def _handle_deterministic_chat(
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
    search_tokens = _dish_search_tokens(text)
    requested_dish_id_match = re.search(r"\bd\d{4}\b", text.casefold())
    requested_dish_id = (
        requested_dish_id_match.group(0).upper()
        if requested_dish_id_match is not None
        else None
    )
    has_catalog_search_match = _has_catalog_search_match(search_tokens, text)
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
        if requested_dish_id is not None and dish.id != requested_dish_id:
            continue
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

    candidates.sort(key=lambda candidate: _candidate_order(candidate, search_tokens))
    candidates = candidates[:10]
    candidates, ai_telemetry = rerank_candidates_with_telemetry(
        text,
        candidates,
        profile,
    )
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
        safe_swaps = []
        for dish in swaps:
            restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
            if restaurant is None:
                continue
            eta_minutes = estimate_eta_minutes(
                dish,
                restaurant,
                lat=profile.lat,
                lng=profile.lng,
                city=city,
            )
            safe_swaps.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "restaurant_name": restaurant.name,
                    "name": dish.name,
                    "price": dish.price,
                    "eta_minutes": eta_minutes,
                    "prep_minutes": dish.prep_minutes,
                    "transit_minutes": eta_minutes - dish.prep_minutes,
                    "allergens": dish.allergens,
                }
            )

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

    needs_clarification: bool = (
        _ambiguous_request(text) and not has_catalog_search_match
    )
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
            "max_eta_minutes": max_eta,
            "spice_min": spice_min,
        },
        deep=True,
    )
    explanations, swap_explanations = build_explanations(
        candidates,
        safe_swaps,
        saved_profile,
        blocked_items,
    )
    tradeoff_summary = build_tradeoff_summary(
        {
            **constraints,
            "budget": max_total,
            "quantity": quantity,
        },
        candidates,
        blocked_items,
        safe_swaps,
    )
    SESSION_STORE.remember_context(
        session_id,
        candidates,
        safe_swaps,
        saved_profile,
        quantity,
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
        "explanations": explanations,
        "swap_explanations": swap_explanations,
        "ai_telemetry": ai_telemetry,
        "tradeoff_summary": tradeoff_summary,
        "tool_trace": [],
    }


def _agent_state(session_id: str, profile: UserProfile) -> dict[str, Any]:
    state = AGENT_SESSIONS.setdefault(
        session_id,
        {
            "profile": profile,
            "last_shown": [],
            "active_confirmation_id": None,
            "awaiting_confirmation": False,
            "awaiting_high_value": False,
            "high_confirmation_requested": False,
            "tool_trace": [],
        },
    )
    state["profile"] = profile
    return state


def _tool_schemas() -> list[dict[str, Any]]:
    try:
        from .mcp_server import mcp
    except ImportError:
        from mcp_server import mcp
    tools: list[dict[str, Any]] = []
    for tool in mcp._tool_manager.list_tools():
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.parameters,
                },
            }
        )
    return tools


def _tool_context(session_id: str, profile: UserProfile) -> SimpleNamespace:
    return SimpleNamespace(
        _user_id=session_id,
        _profile=profile,
        request_context=SimpleNamespace(request=None),
    )


def _execute_mcp_tool(
    tool_name: str,
    arguments: dict[str, Any],
    session_id: str,
    profile: UserProfile,
    text: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        from .mcp_server import (
            add_to_cart,
            cancel_order,
            get_menu,
            place_order,
            preview_order,
            search_restaurants,
            track_order,
            view_cart,
        )
    except ImportError:
        from mcp_server import (
            add_to_cart,
            cancel_order,
            get_menu,
            place_order,
            preview_order,
            search_restaurants,
            track_order,
            view_cart,
        )

    context = _tool_context(session_id, profile)
    state = _agent_state(session_id, profile)
    tool_functions = {
        "search_restaurants": search_restaurants,
        "get_menu": get_menu,
        "add_to_cart": add_to_cart,
        "view_cart": view_cart,
        "preview_order": preview_order,
        "place_order": place_order,
        "track_order": track_order,
        "cancel_order": cancel_order,
    }
    function = tool_functions.get(tool_name)
    if function is None:
        return {
            "error": "unknown_tool",
            "message": f"Unknown tool: {tool_name}",
        }, {"status": "error", "result_summary": "Unknown tool"}

    if tool_name == "place_order":
        if not state["awaiting_confirmation"]:
            return {
                "error": "confirmation_required",
                "message": "Ask the user to confirm after preview_order.",
            }, {
                "status": "blocked",
                "result_summary": "place_order blocked before confirmation",
            }
        confirmation = re.search(
            r"\b(?:yes|confirm|proceed|place it|go ahead)\b",
            text,
            re.IGNORECASE,
        )
        if confirmation is None:
            return {
                "error": "confirmation_required",
                "message": "The user has not explicitly confirmed.",
            }, {
                "status": "blocked",
                "result_summary": "Explicit confirmation missing",
            }
        if state["awaiting_high_value"]:
            if not state["high_confirmation_requested"]:
                state["high_confirmation_requested"] = True
                return {
                    "error": "high_value_confirmation_required",
                    "message": (
                        "Ask for a separate explicit high-value confirmation."
                    ),
                }, {
                    "status": "blocked",
                    "result_summary": "Second high-value confirmation required",
                }
            arguments["confirm_high_value"] = True
        arguments["confirmation_id"] = state["active_confirmation_id"]

    try:
        result = function(ctx=context, **arguments)
        payload = result.model_dump() if hasattr(result, "model_dump") else result
        if tool_name == "search_restaurants":
            state["last_shown"] = [
                item.model_dump() if hasattr(item, "model_dump") else item
                for item in payload
            ]
        elif tool_name == "get_menu":
            state["last_shown"] = payload.get("dishes", [])
        elif tool_name == "add_to_cart":
            state["last_shown"] = payload.get("cart", {}).get("items", [])
        elif tool_name == "preview_order":
            state["active_confirmation_id"] = payload.get("confirmation_id")
            state["awaiting_confirmation"] = bool(
                payload.get("confirmation_id")
            )
            state["awaiting_high_value"] = bool(
                payload.get("requires_double_confirmation")
            )
            state["high_confirmation_requested"] = False
        elif tool_name == "place_order":
            if payload.get("status") == "placed":
                state["active_confirmation_id"] = None
                state["awaiting_confirmation"] = False
                state["awaiting_high_value"] = False
                state["high_confirmation_requested"] = False
        summary = {
            "status": "ok",
            "result_summary": json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
            )[:500],
        }
        return payload, summary
    except Exception as exc:
        logger.exception("MCP tool execution failed: %s", tool_name)
        return {
            "error": "tool_execution_failed",
            "message": str(exc),
        }, {
            "status": "error",
            "result_summary": type(exc).__name__,
        }


def _openrouter_chat(
    session_id: str,
    text: str,
    profile: UserProfile,
) -> dict[str, object]:
    api_key = os.getenv("OPENROUTER_API_KEY")
    llm_enabled = os.getenv("GENIE_LLM_ENABLED", "").lower() == "true"
    model = os.getenv(
        "GENIE_LLM_MODEL",
        "google/gemma-4-26b-a4b-it:free",
    )
    if not api_key or not llm_enabled:
        return _handle_deterministic_chat(session_id, text, profile)

    state = _agent_state(session_id, profile)
    context = {
        "city": profile.city,
        "diet": profile.diet,
        "allergens": profile.allergens,
        "budget": profile.budget,
        "cart": view_cart_state(session_id, profile),
        "last_shown_restaurants_or_dishes": state["last_shown"],
        "active_confirmation_id": state["active_confirmation_id"],
    }
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are Twiggy Genie. Use only the provided MCP tools for "
                "commerce actions. Never invent dishes, prices, availability, "
                "or confirmations. Ask exactly one concise clarifying question "
                "for vague requests. For clear requests, act immediately. "
                "Always preview_order before place_order and wait for explicit "
                "user confirmation. For high-value orders, require a second "
                "explicit confirmation."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {"text": text, "context": context},
                ensure_ascii=False,
            ),
        },
    ]
    tool_trace: list[dict[str, Any]] = []
    for _ in range(6):
        payload = {
            "model": model,
            "messages": messages,
            "tools": _tool_schemas(),
            "tool_choice": "auto",
            "temperature": 0,
        }
        request = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            response_data = post_json(
                request,
                operation="OpenRouter Genie tool calling",
                open_url=urllib.request.urlopen,
            )
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
            code = getattr(exc, "code", None)
            retry_message = (
                "OpenRouter is rate-limited. Please retry in a moment."
                if code == 429
                else "OpenRouter timed out. Please retry in a moment."
            )
            return {
                "status": "retry",
                "reply": retry_message,
                "tool_trace": tool_trace,
                "cart": view_cart_state(session_id, profile),
                "candidates": state["last_shown"],
                "blocked_items": [],
                "safe_swaps": [],
                "shielded_injections": [],
                "applied_constraints": {},
                "ai_telemetry": {
                    "mode": "openrouter_error",
                    "error": type(exc).__name__,
                },
            }

        choice = response_data["choices"][0]["message"]
        tool_calls = choice.get("tool_calls") or []
        if not tool_calls:
            reply = str(choice.get("content") or "")
            return {
                "status": "pending_confirmation",
                "reply": reply,
                "tool_trace": tool_trace,
                "cart": view_cart_state(session_id, profile),
                "candidates": state["last_shown"],
                "blocked_items": [],
                "safe_swaps": [],
                "shielded_injections": [],
                "applied_constraints": {},
                "ai_telemetry": {"mode": "openrouter"},
            }

        messages.append(choice)
        for tool_call in tool_calls:
            function = tool_call.get("function", {})
            tool_name = str(function.get("name", ""))
            try:
                arguments = json.loads(function.get("arguments", "{}"))
            except json.JSONDecodeError:
                arguments = {}
            args_summary = json.dumps(arguments, sort_keys=True)[:250]
            result, trace = _execute_mcp_tool(
                tool_name,
                arguments,
                session_id,
                profile,
                text,
            )
            trace_entry = {
                "tool_name": tool_name,
                "args_summary": args_summary,
                **trace,
            }
            tool_trace.append(trace_entry)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.get("id"),
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    return {
        "status": "retry",
        "reply": "The assistant exceeded its tool-call limit. Please retry.",
        "tool_trace": tool_trace,
        "cart": view_cart_state(session_id, profile),
        "candidates": state["last_shown"],
        "blocked_items": [],
        "safe_swaps": [],
        "shielded_injections": [],
        "applied_constraints": {},
        "ai_telemetry": {"mode": "openrouter_tool_limit"},
    }


def view_cart_state(session_id: str, profile: UserProfile) -> dict[str, Any]:
    try:
        from .mcp_server import view_cart
    except ImportError:
        from mcp_server import view_cart
    result = view_cart(
        session_id=session_id,
        ctx=_tool_context(session_id, profile),
    )
    return result.model_dump()


def handle_chat(
    session_id: str,
    text: str,
    profile: UserProfile,
) -> dict[str, object]:
    if (
        not os.getenv("OPENROUTER_API_KEY")
        or os.getenv("GENIE_LLM_ENABLED", "").lower() != "true"
    ):
        return _handle_deterministic_chat(session_id, text, profile)
    state = AGENT_SESSIONS.get(session_id)
    has_active_turn = bool(
        state
        and (
            state.get("last_shown")
            or state.get("awaiting_confirmation")
            or state.get("active_confirmation_id")
        )
    )
    if (
        _ambiguous_request(text)
        and not has_active_turn
        and not _has_catalog_search_match(
            _dish_search_tokens(text),
            text,
        )
    ):
        return {
            "status": "clarify",
            "reply": "What dish or cuisine would you like, and what should I do?",
            "applied_constraints": {
                "city": profile.city,
                "diet": profile.diet,
                "allergens": profile.allergens,
                "budget": profile.budget,
            },
            "shielded_injections": [],
            "candidates": [],
            "blocked_items": [],
            "safe_swaps": [],
            "cart": view_cart_state(session_id, profile),
            "tool_trace": [],
            "ai_telemetry": {"mode": "clarify_gate"},
        }
    return _openrouter_chat(session_id, text, profile)
