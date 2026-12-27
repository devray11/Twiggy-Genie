"""Typed Streamable HTTP MCP tools for Twiggy Genie."""

import hashlib
import json
import os
import uuid
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel, Field

try:
    from .app import (
        SESSION_STORE,
        _cart_dict,
        _decode_session_token,
        _get_state_store,
        _sync_cart_from_store,
        confirm_cart_for_scope,
        scoped_session_id,
    )
    from .guardrails import (
        build_shielded_restaurants,
        build_dish_refusal,
        sanitize_dish_payload,
        estimate_eta_minutes,
        filter_dishes_by_criteria,
        filter_restaurants_by_criteria,
        is_dish_allowed,
    )
    from .seed import (
        DISHES_BY_RESTAURANT,
        DISHES_BY_ID,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
except ImportError:
    from app import (
        SESSION_STORE,
        _cart_dict,
        _decode_session_token,
        _get_state_store,
        _sync_cart_from_store,
        confirm_cart_for_scope,
        scoped_session_id,
    )
    from guardrails import (
        build_shielded_restaurants,
        build_dish_refusal,
        sanitize_dish_payload,
        estimate_eta_minutes,
        filter_dishes_by_criteria,
        filter_restaurants_by_criteria,
        is_dish_allowed,
    )
    from seed import (
        DISHES_BY_RESTAURANT,
        DISHES_BY_ID,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )


mcp: FastMCP = FastMCP("Twiggy Genie")
SHIELDED_RESTAURANTS = build_shielded_restaurants(RESTAURANTS)
CONFIRMATION_TTL_MINUTES = 15


class CartItemOutput(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartOutput(BaseModel):
    items: list[CartItemOutput]
    subtotal: int
    requires_confirmation: bool = True
    requires_double_confirmation: bool = False
    eta_minutes: int | None = None
    error: str | None = None
    message: str | None = None


class RestaurantOutput(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    price_band: int
    eta_minutes: int
    closed_reason: str | None = None


class MenuOutput(BaseModel):
    restaurant: RestaurantOutput
    dishes: list[dict[str, Any]]
    error: str | None = None
    message: str | None = None


class AddToCartOutput(BaseModel):
    added: bool
    item: CartItemOutput | None = None
    cart: CartOutput
    error: str | None = None
    message: str | None = None
    reason: str | None = None
    blocked_dish_id: str | None = None
    alternatives: list[dict[str, Any]] = Field(default_factory=list)


class PreviewOrderOutput(BaseModel):
    items: list[CartItemOutput]
    subtotal: int
    eta_minutes: int
    confirmation_id: str | None = None
    expires_at: str | None = None
    error: str | None = None
    message: str | None = None
    requires_double_confirmation: bool = False


class PlaceOrderOutput(BaseModel):
    status: str
    order_id: str | None = None
    subtotal: int | None = None
    eta_minutes: int | None = None
    error: str | None = None
    message: str | None = None


class StatusHistoryOutput(BaseModel):
    status: str
    timestamp: str


class TrackOrderOutput(BaseModel):
    order_id: str
    status: str
    lifecycle_status: str
    status_history: list[StatusHistoryOutput]
    error: str | None = None
    message: str | None = None


class CancelOrderOutput(BaseModel):
    order_id: str
    status: str
    status_history: list[StatusHistoryOutput]
    error: str | None = None
    message: str | None = None


def _context_user_id(ctx: Context | None) -> str:
    internal_user_id = getattr(ctx, "_user_id", None)
    if internal_user_id:
        return str(internal_user_id)
    if ctx is None:
        raise PermissionError("Bearer token required")
    request = ctx.request_context.request
    if request is None:
        raise PermissionError("Bearer token required")
    authorization = request.headers.get("Authorization")
    if authorization is None:
        raise PermissionError("Bearer token required")
    scheme, separator, credentials = authorization.partition(" ")
    if not separator or scheme.casefold() != "bearer" or not credentials.strip():
        raise PermissionError("Bearer token required")
    payload = _decode_session_token(credentials.strip())
    return str(payload["sub"])


def _context_profile(ctx: Context | None) -> dict[str, Any]:
    internal_profile = getattr(ctx, "_profile", None)
    if internal_profile is not None:
        return (
            internal_profile.model_dump()
            if hasattr(internal_profile, "model_dump")
            else dict(internal_profile)
        )
    user_id = _context_user_id(ctx)
    user = _get_state_store().get_user_by_id(user_id)
    if user is None:
        raise PermissionError("Invalid bearer token")
    return dict(user["preferences"])


def _cart_for_user(user_id: str, session_id: str) -> tuple[str, dict[str, Any]]:
    cart_key = scoped_session_id(user_id, session_id)
    _sync_cart_from_store(cart_key)
    return cart_key, _cart_dict(cart_key)


def _cart_snapshot_hash(cart: dict[str, Any], eta_minutes: int) -> str:
    snapshot = json.dumps(
        {
            "items": cart["items"],
            "subtotal": cart["subtotal"],
            "eta_minutes": eta_minutes,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


def _cart_eta(cart: dict[str, Any]) -> int:
    eta_values = []
    for item in cart["items"]:
        dish = DISHES_BY_ID.get(str(item["dish_id"]))
        restaurant = RESTAURANTS_BY_ID.get(str(item["restaurant_id"]))
        if dish is not None and restaurant is not None:
            eta_values.append(
                estimate_eta_minutes(dish, restaurant, city=restaurant.city)
            )
    return max(eta_values, default=0)


def _closed_restaurant(cart: dict[str, Any]) -> str | None:
    for item in cart["items"]:
        restaurant = RESTAURANTS_BY_ID.get(str(item["restaurant_id"]))
        if restaurant is not None and not restaurant.is_open:
            return restaurant.name
    return None


def _public_order(order: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in order.items()
        if key != "user_scope"
    }


@mcp.tool()
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    is_open: bool | None = None,
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None,
    max_price: Annotated[int | None, Field(ge=0)] = None,
    price_band: Annotated[int | None, Field(ge=1, le=3)] = None,
    min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
    max_eta: Annotated[int | None, Field(ge=0)] = None,
    exclude_allergens: list[str] | None = None,
    ctx: Context = None,
) -> list[RestaurantOutput]:
    """Search restaurants using the same filters and ETA as the REST API."""
    _context_user_id(ctx)
    matches = filter_restaurants_by_criteria(
        SHIELDED_RESTAURANTS,
        [dish for dishes in DISHES_BY_RESTAURANT.values() for dish in dishes],
        city=city,
        cuisine=cuisine,
        is_open=is_open,
        diet=diet,
        max_price=max_price,
        price_band=price_band,
        min_rating=min_rating,
        max_eta=max_eta,
        exclude_allergens=exclude_allergens or [],
    )
    return [
        RestaurantOutput(
            **restaurant.model_dump(),
            eta_minutes=eta_minutes,
            closed_reason=(
                "restaurant_closed" if not restaurant.is_open else None
            ),
        )
        for restaurant, eta_minutes in matches
    ]


@mcp.tool()
def get_menu(
    restaurant_id: str,
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "nonveg",
    allergens: list[str] | None = None,
    max_price: Annotated[int | None, Field(ge=0)] = None,
    min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
    max_eta: Annotated[int | None, Field(ge=0)] = None,
    exclude_allergens: list[str] | None = None,
    ctx: Context = None,
) -> MenuOutput:
    """Get a filtered menu and deterministic ETA per dish."""
    _context_user_id(ctx)
    restaurant = RESTAURANTS_BY_ID.get(restaurant_id)
    if restaurant is None:
        return MenuOutput(
            restaurant=RestaurantOutput(
                id="",
                name="",
                city="",
                cuisine="",
                rating=0,
                is_open=False,
                price_band=0,
                eta_minutes=0,
            ),
            dishes=[],
            error="restaurant_not_found",
            message="Restaurant not found",
        )
    matches = filter_dishes_by_criteria(
        DISHES_BY_RESTAURANT.get(restaurant_id, []),
        restaurant,
        diet=diet,
        exclude_allergens=(allergens or []) + (exclude_allergens or []),
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        city=restaurant.city,
    )
    restaurant_eta = min(
        (eta_minutes for _, eta_minutes in matches),
        default=0,
    )
    dishes = [
        {**sanitize_dish_payload(dish), "eta_minutes": eta_minutes}
        for dish, eta_minutes in matches
    ] if restaurant.is_open else []
    shielded = next(
        venue for venue in SHIELDED_RESTAURANTS if venue.id == restaurant_id
    )
    return MenuOutput(
        restaurant=RestaurantOutput(
            **shielded.model_dump(),
            eta_minutes=restaurant_eta,
            closed_reason=(
                "restaurant_closed" if not restaurant.is_open else None
            ),
        ),
        dishes=dishes,
    )


@mcp.tool()
def add_to_cart(
    session_id: str,
    dish_id: str,
    quantity: Annotated[int, Field(ge=1, le=100)] = 1,
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "nonveg",
    allergens: list[str] | None = None,
    remove: bool = False,
    replace_dish_id: str | None = None,
    ctx: Context = None,
) -> AddToCartOutput:
    """Add a dish to the authenticated user's cart."""
    user_id = _context_user_id(ctx)
    cart_key = scoped_session_id(user_id, session_id)
    _sync_cart_from_store(cart_key)
    if remove:
        cart = SESSION_STORE.get_cart(cart_key)
        removed = next(
            (item for item in cart if item.dish_id == dish_id),
            None,
        )
        if removed is not None:
            cart.remove(removed)
            _get_state_store().save_cart(cart_key, cart)
        return AddToCartOutput(
            added=False,
            cart=CartOutput(
                **_cart_dict(cart_key),
                eta_minutes=_cart_eta(_cart_dict(cart_key)),
            ),
        )
    if replace_dish_id:
        cart = SESSION_STORE.get_cart(cart_key)
        old = next(
            (item for item in cart if item.dish_id == replace_dish_id),
            None,
        )
        if old is not None:
            cart.remove(old)
            _get_state_store().save_cart(cart_key, cart)
    dish = DISHES_BY_ID.get(dish_id)
    if dish is None:
        return AddToCartOutput(
            added=False,
            cart=CartOutput(items=[], subtotal=0),
            error="dish_not_found",
            message="Dish not found",
        )
    restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
    if restaurant is None:
        return AddToCartOutput(
            added=False,
            cart=CartOutput(items=[], subtotal=0),
            error="restaurant_not_found",
            message="Restaurant not found",
        )
    if not restaurant.is_open:
        return AddToCartOutput(
            added=False,
            cart=CartOutput(items=[], subtotal=0),
            error="restaurant_closed",
            message=f"{restaurant.name} is closed",
        )
    allowed, reasons = is_dish_allowed(
        dish,
        {"diet": diet, "allergens": allergens or []},
    )
    if not allowed:
        user_profile = _context_profile(ctx)
        refusal = build_dish_refusal(
            dish,
            {
                **user_profile,
                "diet": diet,
                "allergens": allergens or [],
            },
            budget=user_profile.get("budget"),
        )
        return AddToCartOutput(
            added=False,
            cart=CartOutput(items=[], subtotal=0),
            error="dish_blocked",
            message=", ".join(reasons),
            reason=refusal["reason"],
            blocked_dish_id=dish.id,
            alternatives=refusal["alternatives"],
        )
    existing = next(
        (item for item in SESSION_STORE.get_cart(cart_key) if item.dish_id == dish_id),
        None,
    )
    if existing is not None:
        item, _ = SESSION_STORE.set_item_quantity(
            cart_key,
            dish_id,
            quantity,
        )
    else:
        item, _ = SESSION_STORE.add_item(cart_key, dish_id, quantity)
    if item is None:
        return AddToCartOutput(
            added=False,
            cart=CartOutput(items=[], subtotal=0),
            error="cart_error",
            message="Cart item could not be added",
        )
    _get_state_store().save_cart(cart_key, SESSION_STORE.get_cart(cart_key))
    cart = _cart_dict(cart_key)
    return AddToCartOutput(
        added=True,
        item=CartItemOutput(**item.model_dump()),
        cart=CartOutput(**cart, eta_minutes=_cart_eta(cart)),
    )


@mcp.tool()
def view_cart(
    session_id: str,
    ctx: Context = None,
) -> CartOutput:
    """View the authenticated user's current cart."""
    user_id = _context_user_id(ctx)
    _, cart = _cart_for_user(user_id, session_id)
    return CartOutput(**cart, eta_minutes=_cart_eta(cart))


@mcp.tool()
def preview_order(
    session_id: str,
    ctx: Context = None,
) -> PreviewOrderOutput:
    """Create a short-lived confirmation bound to the current cart snapshot."""
    user_id = _context_user_id(ctx)
    _, cart = _cart_for_user(user_id, session_id)
    if not cart["items"]:
        return PreviewOrderOutput(
            items=[],
            subtotal=0,
            eta_minutes=0,
            error="cart_empty",
            message="Cart is empty",
        )
    closed_name = _closed_restaurant(cart)
    if closed_name is not None:
        return PreviewOrderOutput(
            items=[],
            subtotal=0,
            eta_minutes=0,
            error="restaurant_closed",
            message=f"{closed_name} is closed",
        )
    eta_minutes = _cart_eta(cart)
    confirmation_id = str(uuid.uuid4())
    expires_at = _get_state_store().create_order_confirmation(
        confirmation_id=confirmation_id,
        user_id=user_id,
        cart_snapshot_hash=_cart_snapshot_hash(cart, eta_minutes),
        ttl_minutes=CONFIRMATION_TTL_MINUTES,
    )
    return PreviewOrderOutput(
        items=[CartItemOutput(**item) for item in cart["items"]],
        subtotal=int(cart["subtotal"]),
        eta_minutes=eta_minutes,
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        requires_double_confirmation=int(cart["subtotal"]) > 2000,
    )


@mcp.tool()
def place_order(
    session_id: str,
    confirmation_id: str | None = None,
    confirm_high_value: bool = False,
    ctx: Context = None,
) -> PlaceOrderOutput:
    """Place an order only after validating the backend confirmation record."""
    user_id = _context_user_id(ctx)
    cart_key, cart = _cart_for_user(user_id, session_id)
    if not confirmation_id:
        return PlaceOrderOutput(
            status="refused",
            error="missing_confirmation",
            message="confirmation_id is required",
        )
    eta_minutes = _cart_eta(cart)
    if int(cart["subtotal"]) > 2000 and not confirm_high_value:
        return PlaceOrderOutput(
            status="refused",
            error="high_value_confirmation_required",
            message="confirm_high_value=True is required for orders over ₹2,000",
        )
    consume_result = _get_state_store().consume_order_confirmation(
        confirmation_id=confirmation_id,
        user_id=user_id,
        cart_snapshot_hash=_cart_snapshot_hash(cart, eta_minutes),
    )
    error_messages = {
        "unknown_confirmation": "Unknown confirmation_id",
        "cross_user_confirmation": "confirmation_id belongs to another user",
        "confirmation_used": "confirmation_id has already been used",
        "expired_confirmation": "confirmation_id has expired",
        "cart_changed": "Cart changed since preview_order",
    }
    if consume_result != "consumed":
        return PlaceOrderOutput(
            status="refused",
            error=consume_result,
            message=error_messages[consume_result],
        )
    if not cart["items"]:
        return PlaceOrderOutput(
            status="refused",
            error="cart_empty",
            message="Cart is empty",
        )
    closed_name = _closed_restaurant(cart)
    if closed_name is not None:
        return PlaceOrderOutput(
            status="refused",
            error="restaurant_closed",
            message=f"{closed_name} is closed",
        )
    result = confirm_cart_for_scope(
        cart_key=cart_key,
        owner_key=user_id,
        confirmed=True,
        double_confirmed=True,
        require_double_token=False,
    )
    if result["status"] != "placed":
        return PlaceOrderOutput(
            status=result["status"],
            error=result.get("reason"),
            message=result.get("reason", "Order could not be placed"),
        )
    return PlaceOrderOutput(
        status="placed",
        order_id=str(result["order_id"]),
        subtotal=int(result["subtotal"]),
        eta_minutes=int(result["eta_minutes"]),
    )


@mcp.tool()
def track_order(
    order_id: str,
    ctx: Context = None,
) -> TrackOrderOutput:
    """Track an authenticated user's order."""
    user_id = _context_user_id(ctx)
    order = _get_state_store().get_order(order_id)
    if order is None or order["user_scope"] != user_id:
        return TrackOrderOutput(
            order_id=order_id,
            status="not_found",
            lifecycle_status="NOT_FOUND",
            status_history=[],
            error="order_not_found",
            message="Order not found",
        )
    return TrackOrderOutput(
        order_id=order["order_id"],
        status=order["status"],
        lifecycle_status=order["lifecycle_status"],
        status_history=[
            StatusHistoryOutput(**item)
            for item in order["status_history"]
        ],
    )


@mcp.tool()
def cancel_order(
    order_id: str,
    ctx: Context = None,
) -> CancelOrderOutput:
    """Cancel an authenticated user's order before dispatch."""
    user_id = _context_user_id(ctx)
    order = _get_state_store().get_order(order_id)
    if order is None or order["user_scope"] != user_id:
        return CancelOrderOutput(
            order_id=order_id,
            status="not_found",
            status_history=[],
            error="order_not_found",
            message="Order not found",
        )
    if str(order["status"]).lower() not in {
        "placed",
        "accepted",
        "preparing",
    }:
        return CancelOrderOutput(
            order_id=order_id,
            status=order["status"],
            status_history=[
                StatusHistoryOutput(**item)
                for item in order["status_history"]
            ],
            error="cancel_not_allowed",
            message="Order can only be cancelled before dispatch",
        )
    order["status"] = "cancelled"
    _get_state_store().save_order(order)
    saved = _get_state_store().get_order(order_id)
    if saved is None:
        raise RuntimeError("Order disappeared after cancellation")
    return CancelOrderOutput(
        order_id=saved["order_id"],
        status=saved["status"],
        status_history=[
            StatusHistoryOutput(**item)
            for item in saved["status_history"]
        ],
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
