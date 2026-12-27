"""MCP tools for Twiggy Genie.

Set ``MCP_AUTH_TOKEN`` to require an ``api_key`` argument on every tool call.
Authentication failures return ``{"error": "unauthorized",
"code": "invalid_api_key"}``. Other tool error codes are ``restaurant_not_found``,
``dish_not_found``, ``restaurant_closed``, ``invalid_quantity``, and
``dish_blocked``. ``confirm_order`` returns the cart statuses ``cart_empty``,
``needs_double_confirmation``, ``pending_confirmation``, ``refused``, or
``placed``.
"""

import os
import secrets
import uuid
from typing import Any

from mcp.server.fastmcp import FastMCP

try:
    from .app import (
        _cart_add,
        confirm_cart_for_scope,
        get_user_scope,
        scoped_session_id,
    )
    from .eval_runner import run_eval
    from .guardrails import (
        build_shielded_restaurants,
        is_dish_allowed,
    )
    from .models import UserProfile
    from .seed import (
        DISHES_BY_RESTAURANT,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
except ImportError:
    from app import (
        _cart_add,
        confirm_cart_for_scope,
        get_user_scope,
        scoped_session_id,
    )
    from eval_runner import run_eval
    from guardrails import build_shielded_restaurants, is_dish_allowed
    from models import UserProfile
    from seed import DISHES_BY_RESTAURANT, RESTAURANTS, RESTAURANTS_BY_ID


mcp: FastMCP = FastMCP("Twiggy Genie")
SHIELDED_RESTAURANTS = build_shielded_restaurants(RESTAURANTS)


def _authorization_error(api_key: str | None) -> dict[str, str] | None:
    expected_token = os.getenv("MCP_AUTH_TOKEN")
    if expected_token and (
        api_key is None or not secrets.compare_digest(expected_token, api_key)
    ):
        return {"error": "unauthorized", "code": "invalid_api_key"}
    return None


@mcp.tool()
def search_restaurants(
    city: str | None = None,
    is_open: bool | None = None,
    api_key: str | None = None,
) -> list[dict[str, Any]] | dict[str, str]:
    """Search by city/open status; error code: invalid_api_key."""
    auth_error = _authorization_error(api_key)
    if auth_error is not None:
        return auth_error
    return [
        restaurant.model_dump()
        for restaurant in SHIELDED_RESTAURANTS
        if (city is None or restaurant.city.casefold() == city.casefold())
        and (is_open is None or restaurant.is_open is is_open)
    ]


@mcp.tool()
def get_menu(
    restaurant_id: str,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    max_price: int | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Get a filtered menu; errors: invalid_api_key, restaurant_not_found."""
    auth_error = _authorization_error(api_key)
    if auth_error is not None:
        return auth_error
    restaurant = RESTAURANTS_BY_ID.get(restaurant_id)
    if restaurant is None:
        return {"error": "restaurant_not_found", "code": "restaurant_not_found"}

    requested_allergens: list[str] = allergens or []
    profile: UserProfile = UserProfile(
        diet=diet,
        allergens=requested_allergens,
        city=restaurant.city,
    )
    dishes: list[dict[str, Any]] = []
    for dish in DISHES_BY_RESTAURANT.get(restaurant_id, []):
        allowed, _ = is_dish_allowed(dish, profile)
        if allowed and (max_price is None or dish.price <= max_price):
            dishes.append(dish.model_dump())
    shielded = next(
        venue for venue in SHIELDED_RESTAURANTS if venue.id == restaurant_id
    )
    return {
        "restaurant": shielded.model_dump(),
        "dishes": dishes,
    }


@mcp.tool()
def add_to_cart(
    session_id: str,
    dish_id: str,
    quantity: int = 1,
    user_token: str = "anonymous",
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    request_id: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Add a safe dish; errors: invalid_api_key, dish_not_found, dish_blocked,
    restaurant_closed, invalid_quantity.
    """
    auth_error = _authorization_error(api_key)
    if auth_error is not None:
        return auth_error
    dish = next(
        (item for menu in DISHES_BY_RESTAURANT.values() for item in menu if item.id == dish_id),
        None,
    )
    if dish is None:
        return {
            "added": False,
            "code": "dish_not_found",
            "blocked_reasons": ["dish_not_found"],
        }
    restaurant = RESTAURANTS_BY_ID[dish.restaurant_id]
    allowed, reasons = is_dish_allowed(
        dish,
        UserProfile(
            diet=diet,
            allergens=allergens or [],
            city=restaurant.city,
        ),
    )
    if not allowed:
        return {
            "added": False,
            "code": "dish_blocked",
            "blocked_reasons": reasons,
        }
    if not restaurant.is_open:
        return {
            "added": False,
            "code": "restaurant_closed",
            "blocked_reasons": ["restaurant_closed"],
        }
    if not 1 <= quantity <= 100:
        return {
            "added": False,
            "code": "invalid_quantity",
            "blocked_reasons": ["invalid_quantity"],
        }

    owner_key: str = get_user_scope(user_token)
    cart_key: str = scoped_session_id(owner_key, session_id)
    return _cart_add(
        cart_key,
        dish_id,
        quantity,
        diet,
        allergens or [],
        owner_key=owner_key,
        request_id=request_id or str(uuid.uuid4()),
    )


@mcp.tool()
def confirm_order(
    session_id: str,
    confirmed: bool,
    user_token: str = "anonymous",
    double_confirmation_token: str | None = None,
    request_id: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Confirm a cart; errors/statuses: invalid_api_key, cart_empty,
    needs_double_confirmation, pending_confirmation, refused, placed.
    """
    auth_error = _authorization_error(api_key)
    if auth_error is not None:
        return auth_error
    owner_key: str = get_user_scope(user_token)
    cart_key: str = scoped_session_id(owner_key, session_id)
    return confirm_cart_for_scope(
        cart_key=cart_key,
        owner_key=owner_key,
        confirmed=confirmed,
        double_confirmation_token=double_confirmation_token,
        require_double_token=True,
        request_id=request_id or str(uuid.uuid4()),
    )


@mcp.tool()
def run_evals(
    limit: int | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run deterministic evaluations; error code: invalid_api_key."""
    auth_error = _authorization_error(api_key)
    if auth_error is not None:
        return auth_error
    return run_eval(limit)


if __name__ == "__main__":
    mcp.run(transport="stdio")
