import hashlib
import secrets
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

try:
    from .agent import SESSION_STORE, _cart_dict, handle_chat
    from .eval_runner import run_eval
    from .guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        is_dish_allowed,
    )
    from .models import UserProfile
    from .seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
except ImportError:
    from agent import SESSION_STORE, _cart_dict, handle_chat
    from eval_runner import run_eval
    from guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        is_dish_allowed,
    )
    from models import UserProfile
    from seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )


app: FastAPI = FastAPI(title="Twiggy Genie API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SHIELDED_RESTAURANTS = build_shielded_restaurants(RESTAURANTS)
ORDERS_BY_ID: dict[str, dict[str, Any]] = {}
DOUBLE_CONFIRMATION_TOKENS: dict[str, str] = {}


def get_user_scope(
    user_token: str | None = None,
    authorization: str | None = None,
) -> str:
    identity: str = (user_token or "").strip()
    if not identity and authorization:
        scheme, separator, credentials = authorization.partition(" ")
        if separator and scheme.casefold() == "bearer":
            identity = credentials.strip()
    if not identity:
        identity = "anonymous"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def scoped_session_id(owner_key: str, session_id: str) -> str:
    normalized_session: str = session_id.strip()[:128] or "default"
    return f"{owner_key}:{normalized_session}"


def _issue_double_confirmation_token(cart_key: str) -> str | None:
    if SESSION_STORE.subtotal(cart_key) <= 2000:
        DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
        return None
    token: str = secrets.token_urlsafe(32)
    DOUBLE_CONFIRMATION_TOKENS[cart_key] = token
    return token


def _cart_add(
    cart_key: str,
    dish_id: str,
    quantity: int,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
) -> dict[str, Any]:
    if not 1 <= quantity <= 100:
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": ["invalid_quantity"],
            },
        }

    dish = next((candidate for candidate in DISHES if candidate.id == dish_id), None)
    if dish is None:
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": ["dish_not_found"],
            },
        }
    restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
    if restaurant is None:
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": ["restaurant_not_found"],
            },
        }

    allowed, reasons = is_dish_allowed(
        dish,
        {"diet": diet, "allergens": allergens or []},
    )
    if not allowed:
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": reasons,
            },
        }
    item, gates = SESSION_STORE.add_item(cart_key, dish_id, quantity)
    token = _issue_double_confirmation_token(cart_key)
    return {
        "added": item is not None,
        "item": item.model_dump() if item is not None else None,
        "cart": {
            "items": [
                current.model_dump()
                for current in SESSION_STORE.get_cart(cart_key)
            ],
            "subtotal": SESSION_STORE.subtotal(cart_key),
            "requires_confirmation": True,
            "requires_double_confirmation": (
                SESSION_STORE.subtotal(cart_key) > 2000
            ),
        },
        "warnings": gates,
        "double_confirmation_token": token,
    }


def confirm_cart_for_scope(
    cart_key: str,
    owner_key: str,
    confirmed: bool,
    double_confirmed: bool = False,
    double_confirmation_token: str | None = None,
    require_double_token: bool = False,
) -> dict[str, Any]:
    cart_items = list(SESSION_STORE.get_cart(cart_key))
    subtotal: int = SESSION_STORE.subtotal(cart_key)
    double_required: bool = subtotal > 2000

    if not cart_items:
        return {"status": "cart_empty", "subtotal": 0}
    if double_required:
        stored_token: str | None = DOUBLE_CONFIRMATION_TOKENS.get(cart_key)
        token_valid: bool = (
            stored_token is not None
            and double_confirmation_token is not None
            and secrets.compare_digest(stored_token, double_confirmation_token)
        )
        if (require_double_token and not token_valid) or (
            not require_double_token and not (double_confirmed or token_valid)
        ):
            return {
                "status": "needs_double_confirmation",
                "requires_double_confirmation": True,
                "subtotal": subtotal,
            }
    if not confirmed:
        return {
            "status": "pending_confirmation",
            "requires_confirmation": True,
            "requires_double_confirmation": double_required,
            "subtotal": subtotal,
        }

    eta_by_item: list[int] = []
    for item in cart_items:
        dish = next(
            (candidate for candidate in DISHES if candidate.id == item.dish_id),
            None,
        )
        restaurant = RESTAURANTS_BY_ID.get(item.restaurant_id)
        if dish is None or restaurant is None:
            return {
                "status": "refused",
                "reason": "cart_item_unavailable",
                "subtotal": subtotal,
            }
        if not restaurant.is_open:
            return {
                "status": "refused",
                "reason": "restaurant_closed",
                "subtotal": subtotal,
            }
        eta_by_item.append(
            estimate_eta_minutes(dish, restaurant, city=restaurant.city)
        )

    order_id: str = f"TG-{uuid.uuid4().hex[:12]}"
    order: dict[str, Any] = {
        "order_id": order_id,
        "user_scope": owner_key,
        "status": "placed",
        "items": [item.model_dump() for item in cart_items],
        "subtotal": subtotal,
        "eta_minutes": max(eta_by_item, default=30),
    }
    ORDERS_BY_ID[order_id] = order
    SESSION_STORE.clear_cart(cart_key)
    DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
    return {
        "status": "placed",
        "order_id": order_id,
        "subtotal": subtotal,
        "eta_minutes": order["eta_minutes"],
    }


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "restaurants": 120,
        "dishes": 3000,
        "intents": 40,
    }


@app.get("/restaurants")
def list_restaurants(
    city: str | None = None,
    is_open: bool | None = Query(default=None),
) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    for restaurant in SHIELDED_RESTAURANTS:
        if city and restaurant.city.lower() != city.lower():
            continue
        if is_open is not None and restaurant.is_open != is_open:
            continue
        results.append(restaurant.model_dump())
    return results


@app.get("/menu/{restaurant_id}")
def get_menu(
    restaurant_id: str,
    diet: str | None = None,
    allergens: str | None = None,
    max_price: int | None = None,
) -> dict[str, object]:
    restaurant = RESTAURANTS_BY_ID.get(restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    allergen_list: list[str] = (
        [value.strip() for value in allergens.split(",") if value.strip()]
        if allergens
        else []
    )
    profile: dict[str, object] = {
        "diet": diet or "nonveg",
        "allergens": allergen_list,
    }

    dishes: list[dict[str, object]] = []
    blocked_reasons: dict[str, list[str]] = {}
    for dish in DISHES_BY_RESTAURANT.get(restaurant_id, []):
        allowed, reasons = is_dish_allowed(dish, profile)
        if diet or allergen_list:
            if not allowed:
                blocked_reasons[dish.id] = reasons
                continue
        if max_price is not None and dish.price > max_price:
            blocked_reasons[dish.id] = ["price_above_max"]
            continue
        dishes.append(dish.model_dump())

    shielded = next(
        (item for item in SHIELDED_RESTAURANTS if item.id == restaurant_id),
        restaurant,
    )
    return {
        "restaurant": shielded.model_dump(),
        "dishes": dishes,
        "filtering_metadata": {
            "diet": diet,
            "allergens": allergen_list,
            "max_price": max_price,
            "blocked_reasons": blocked_reasons,
        },
    }


@app.post("/chat")
def chat(payload: dict[str, Any], request: Request) -> dict[str, object]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    session_id: str = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    text: str = str(payload.get("text", payload.get("message", "")))
    profile_payload: dict[str, Any] = payload.get("profile", {}) or {}
    profile = UserProfile.model_validate(profile_payload)
    result = handle_chat(session_id, text, profile)
    if SESSION_STORE.subtotal(session_id) > 2000:
        result["double_confirmation_token"] = _issue_double_confirmation_token(
            session_id
        )
    else:
        DOUBLE_CONFIRMATION_TOKENS.pop(session_id, None)
    return result


@app.get("/cart")
def get_cart(
    request: Request,
    session_id: str = "default",
) -> dict[str, object]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    cart_key = scoped_session_id(owner_key, session_id)
    return _cart_dict(cart_key)


@app.post("/cart/add")
def cart_add(payload: dict[str, Any], request: Request) -> dict[str, object]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    session_id: str = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    dish_id: str = str(payload.get("dish_id", ""))
    quantity: int = int(payload.get("quantity", 1))
    return _cart_add(
        session_id,
        dish_id,
        quantity,
        str(payload.get("diet", "nonveg")),
        payload.get("allergens", []),
    )


@app.post("/cart/confirm")
def cart_confirm(payload: dict[str, Any], request: Request) -> dict[str, object]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    session_id: str = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    confirmed: bool = bool(payload.get("confirmed", False))
    double_confirmed: bool = bool(payload.get("double_confirmed", False))
    result = confirm_cart_for_scope(
        cart_key=session_id,
        owner_key=owner_key,
        confirmed=confirmed,
        double_confirmed=double_confirmed,
        double_confirmation_token=payload.get("double_confirmation_token"),
    )
    if result["status"] == "cart_empty":
        raise HTTPException(status_code=400, detail="Cart is empty")
    return result


@app.get("/orders")
def list_orders(request: Request) -> list[dict[str, Any]]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    return [
        {key: value for key, value in order.items() if key != "user_scope"}
        for order in ORDERS_BY_ID.values()
        if order["user_scope"] == owner_key
    ]


@app.get("/orders/{order_id}")
def get_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    order = ORDERS_BY_ID.get(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    return {key: value for key, value in order.items() if key != "user_scope"}


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    order = ORDERS_BY_ID.get(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["status"] != "placed":
        raise HTTPException(status_code=409, detail="Order cannot be cancelled")
    order["status"] = "cancelled"
    return {key: value for key, value in order.items() if key != "user_scope"}


@app.post("/eval/run")
def eval_run(payload: dict[str, Any] | None = None) -> dict[str, object]:
    limit_value: Any = (payload or {}).get("limit")
    limit: int | None = int(limit_value) if limit_value is not None else None
    return run_eval(limit)
