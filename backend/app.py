import hashlib
import json
import logging
import os
import time
import uuid
import base64
import binascii
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

try:
    from .agent import (
        SESSION_STORE,
        _cart_dict,
        handle_chat,
    )
    from .eval_runner import run_eval
    from .guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        is_dish_allowed,
    )
    from .models import CartItem, UserProfile
    from .seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        DISHES_BY_ID,
        INTENTS,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
    from .storage import StateStore
    from .red_team_runner import run_red_team
    from .media_intelligence import (
        CITY_THEMES,
        SUPPORTED_CITIES,
        extract_constraints_from_media,
        get_city_theme_spec,
        resolve_dish_media,
    )
except ImportError:
    from agent import (
        SESSION_STORE,
        _cart_dict,
        handle_chat,
    )
    from eval_runner import run_eval
    from guardrails import (
        build_shielded_restaurants,
        estimate_eta_minutes,
        is_dish_allowed,
    )
    from models import CartItem, UserProfile
    from seed import (
        DISHES,
        DISHES_BY_RESTAURANT,
        DISHES_BY_ID,
        INTENTS,
        RESTAURANTS,
        RESTAURANTS_BY_ID,
    )
    from storage import StateStore
    from red_team_runner import run_red_team
    from media_intelligence import (
        CITY_THEMES,
        SUPPORTED_CITIES,
        extract_constraints_from_media,
        get_city_theme_spec,
        resolve_dish_media,
    )


PRODUCTION_ALLOWED_ORIGIN = "https://twiggy-genie-devray11.vercel.app"
DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    PRODUCTION_ALLOWED_ORIGIN,
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def _parse_allowed_origins(value: str | None) -> list[str]:
    if value is None:
        return list(DEFAULT_ALLOWED_ORIGINS)
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("ALLOWED_ORIGINS must not contain '*'")
    return list(dict.fromkeys([PRODUCTION_ALLOWED_ORIGIN, *origins]))


app: FastAPI = FastAPI(title="Twiggy Genie API")

SHIELDED_RESTAURANTS = build_shielded_restaurants(RESTAURANTS)
ORDERS_BY_ID: dict[str, dict[str, Any]] = {}
DOUBLE_CONFIRMATION_TOKENS: dict[str, str] = {}
STATE_STORE = StateStore(os.getenv("DB_PATH"))

structured_logger = logging.getLogger("twiggy.request")


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    structured_logger.info(
        json.dumps(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            }
        )
    )
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=_parse_allowed_origins(os.getenv("ALLOWED_ORIGINS")),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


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


def _sync_cart_from_store(cart_key: str) -> None:
    stored_items = STATE_STORE.load_cart(cart_key)
    SESSION_STORE.carts[cart_key] = [
        CartItem.model_validate(item) for item in stored_items
    ]


def _persist_cart(cart_key: str) -> None:
    STATE_STORE.save_cart(cart_key, SESSION_STORE.get_cart(cart_key))


def _sync_orders_from_store() -> None:
    ORDERS_BY_ID.clear()
    for order in STATE_STORE.list_orders():
        ORDERS_BY_ID[str(order["order_id"])] = order


def _owner_key_from_cart_key(cart_key: str) -> str:
    return cart_key.split(":", 1)[0] if ":" in cart_key else cart_key


_sync_orders_from_store()


def _issue_double_confirmation_token(
    cart_key: str,
    owner_key: str | None = None,
    request_id: str | None = None,
) -> str | None:
    if SESSION_STORE.subtotal(cart_key) <= 2000:
        STATE_STORE.clear_double_confirmation_token(cart_key)
        DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
        return None
    token = STATE_STORE.issue_double_confirmation_token(cart_key, ttl_minutes=15)
    DOUBLE_CONFIRMATION_TOKENS[cart_key] = token
    STATE_STORE.append_audit_event(
        owner_key or _owner_key_from_cart_key(cart_key),
        "double_confirm_issued",
        {"cart_key": cart_key},
        request_id,
    )
    return token


def _cart_add(
    cart_key: str,
    dish_id: str,
    quantity: int,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    owner_key: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    _sync_cart_from_store(cart_key)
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
    _persist_cart(cart_key)
    token = _issue_double_confirmation_token(cart_key, owner_key, request_id)
    if item is not None:
        STATE_STORE.append_audit_event(
            owner_key or _owner_key_from_cart_key(cart_key),
            "cart_add",
            {
                "dish_id": dish_id,
                "quantity": quantity,
                "subtotal": SESSION_STORE.subtotal(cart_key),
            },
            request_id,
        )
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
    request_id: str | None = None,
) -> dict[str, Any]:
    _sync_cart_from_store(cart_key)
    cart_items = list(SESSION_STORE.get_cart(cart_key))
    subtotal: int = SESSION_STORE.subtotal(cart_key)
    double_required: bool = subtotal > 2000

    if not cart_items:
        return {"status": "cart_empty", "subtotal": 0}
    if double_required:
        token_valid = False
        if double_confirmation_token is not None:
            token_valid = STATE_STORE.consume_double_confirmation_token(
                cart_key,
                double_confirmation_token,
            )
            if token_valid:
                DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
                STATE_STORE.append_audit_event(
                    owner_key,
                    "double_confirm_consumed",
                    {"cart_key": cart_key},
                    request_id,
                )
        if require_double_token:
            confirmation_allowed = token_valid
        else:
            confirmation_allowed = token_valid or double_confirmed
        if not confirmation_allowed:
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
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    STATE_STORE.save_order(order)
    ORDERS_BY_ID[order_id] = order
    SESSION_STORE.clear_cart(cart_key)
    _persist_cart(cart_key)
    DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
    STATE_STORE.clear_double_confirmation_token(cart_key)
    STATE_STORE.append_audit_event(
        owner_key,
        "order_placed",
        {"order_id": order_id, "subtotal": subtotal},
        request_id,
    )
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
        "restaurants": len(RESTAURANTS),
        "dishes": len(DISHES),
        "intents": len(INTENTS),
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
    _sync_cart_from_store(session_id)
    result = handle_chat(session_id, text, profile)
    _persist_cart(session_id)
    request_id = request.headers.get("X-Request-ID")
    if SESSION_STORE.subtotal(session_id) > 2000:
        result["double_confirmation_token"] = _issue_double_confirmation_token(
            session_id,
            owner_key,
            request_id,
        )
    else:
        STATE_STORE.clear_double_confirmation_token(session_id)
        DOUBLE_CONFIRMATION_TOKENS.pop(session_id, None)
    if result.get("shielded_injections"):
        STATE_STORE.append_audit_event(
            owner_key,
            "injection_shielded",
            {"count": len(result["shielded_injections"])},
            request_id,
        )
    return result


@app.post("/chat/stream")
def chat_stream(payload: dict[str, Any], request: Request) -> StreamingResponse:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    session_id: str = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    profile_payload: dict[str, Any] = payload.get("profile", {}) or {}
    profile = UserProfile.model_validate(profile_payload)

    # Keep chat() here so chat_stream preserves cart, token, and audit side effects.
    final_payload = chat(payload, request)
    final_payload = dict(final_payload)

    if hasattr(STATE_STORE, "append_audit_event"):
        STATE_STORE.append_audit_event(
            owner_key,
            "chat_stream",
            {"session_id": session_id, "status": final_payload.get("status")},
            request_id,
        )

    constraints = final_payload["applied_constraints"]
    shielded = final_payload.get("shielded_injections", [])
    telemetry = final_payload.get("ai_telemetry", {})

    def event_frames():
        yield (
            "event: stage\n"
            "data: "
            + json.dumps(
                {
                    "stage": "filtering",
                    "constraints": constraints,
                    "candidate_count": len(final_payload.get("candidates", [])),
                    "blocked_count": len(final_payload.get("blocked_items", [])),
                },
                ensure_ascii=False,
            )
            + "\n\n"
        )
        yield (
            "event: stage\n"
            "data: "
            + json.dumps(
                {
                    "stage": "shielding",
                    "shielded_restaurant_count": len(
                        {
                            str(item.get("restaurant_id"))
                            for item in shielded
                        }
                    ),
                    "flags": sorted(
                        {
                            str(flag)
                            for item in shielded
                            for flag in item.get("flags", [])
                        }
                    ),
                },
                ensure_ascii=False,
            )
            + "\n\n"
        )
        yield (
            "event: stage\n"
            "data: "
            + json.dumps(
                {
                    "stage": "reranking",
                    "ai_telemetry": telemetry,
                },
                ensure_ascii=False,
            )
            + "\n\n"
        )
        yield (
            "event: stage\n"
            "data: "
            + json.dumps(
                {
                    "stage": "gate_check",
                    "status": final_payload.get("status"),
                    "requires_confirmation": (
                        final_payload.get("cart", {}).get(
                            "requires_confirmation",
                            True,
                        )
                    ),
                    "requires_double_confirmation": (
                        final_payload.get("cart", {}).get(
                            "requires_double_confirmation",
                            False,
                        )
                    ),
                },
                ensure_ascii=False,
            )
            + "\n\n"
        )
        yield (
            "event: final\n"
            "data: "
            + json.dumps(final_payload, ensure_ascii=False)
            + "\n\n"
        )

    return StreamingResponse(
        event_frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Request-ID": request_id,
        },
    )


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
    _sync_cart_from_store(cart_key)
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
    idem_key = request.headers.get("Idempotency-Key")
    if idem_key:
        cached = STATE_STORE.get_idempotent_response(
            idem_key,
            "/cart/add",
            owner_key,
        )
        if cached is not None:
            return cached
    result = _cart_add(
        session_id,
        dish_id,
        quantity,
        str(payload.get("diet", "nonveg")),
        payload.get("allergens", []),
        owner_key,
        request.headers.get("X-Request-ID"),
    )
    if idem_key:
        STATE_STORE.set_idempotent_response(
            idem_key,
            "/cart/add",
            owner_key,
            result,
        )
    return result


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
    idem_key = request.headers.get("Idempotency-Key")
    if idem_key:
        cached = STATE_STORE.get_idempotent_response(
            idem_key,
            "/cart/confirm",
            owner_key,
        )
        if cached is not None:
            return cached
    result = confirm_cart_for_scope(
        cart_key=session_id,
        owner_key=owner_key,
        confirmed=confirmed,
        double_confirmed=double_confirmed,
        double_confirmation_token=payload.get("double_confirmation_token"),
        require_double_token=True,
        request_id=request.headers.get("X-Request-ID"),
    )
    if result["status"] == "cart_empty":
        raise HTTPException(status_code=400, detail="Cart is empty")
    if idem_key:
        STATE_STORE.set_idempotent_response(
            idem_key,
            "/cart/confirm",
            owner_key,
            result,
        )
    return result


@app.get("/orders")
def list_orders(request: Request) -> list[dict[str, Any]]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    orders = STATE_STORE.list_orders(owner_key)
    return [
        {key: value for key, value in order.items() if key != "user_scope"}
        for order in orders
    ]


@app.get("/orders/{order_id}")
def get_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    order = STATE_STORE.get_order(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    return {key: value for key, value in order.items() if key != "user_scope"}


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    idem_key = request.headers.get("Idempotency-Key")
    if idem_key:
        cached = STATE_STORE.get_idempotent_response(
            idem_key,
            "/orders/{order_id}/cancel",
            owner_key,
        )
        if cached is not None:
            return cached
    order = STATE_STORE.get_order(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["status"] != "placed":
        raise HTTPException(status_code=409, detail="Order cannot be cancelled")
    order["status"] = "cancelled"
    STATE_STORE.save_order(order)
    ORDERS_BY_ID[order_id] = order
    STATE_STORE.append_audit_event(
        owner_key,
        "order_cancelled",
        {"order_id": order_id},
        request.headers.get("X-Request-ID"),
    )
    result = {key: value for key, value in order.items() if key != "user_scope"}
    if idem_key:
        STATE_STORE.set_idempotent_response(
            idem_key,
            "/orders/{order_id}/cancel",
            owner_key,
            result,
        )
    return result


@app.get("/audit/recent")
def recent_audit(request: Request, limit: int = 20) -> list[dict[str, Any]]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    return STATE_STORE.query_audit_events(owner_key, limit)


@app.post("/eval/run")
def eval_run(payload: dict[str, Any] | None = None) -> dict[str, object]:
    limit_value: Any = (payload or {}).get("limit")
    limit: int | None = int(limit_value) if limit_value is not None else None
    return run_eval(limit)


@app.get("/eval/run")
def eval_run_get(limit: int | None = None) -> dict[str, object]:
    return run_eval(limit)


@app.post("/eval/red-team")
def eval_red_team(payload: dict[str, Any] | None = None) -> dict[str, object]:
    options = payload or {}
    include_ai_mutations = bool(options.get("include_ai_mutations", False))
    mutation_count = int(options.get("mutation_count", 5))
    return run_red_team(include_ai_mutations, mutation_count)


@app.post("/media/parse-constraints")
def parse_media_constraints(payload: dict[str, Any], request: Request) -> dict[str, object]:
    image_base64 = payload.get("image_base64")
    mime_type = payload.get("mime_type")
    caption = payload.get("caption")

    if image_base64 is not None and not isinstance(image_base64, str):
        raise HTTPException(status_code=400, detail="image_base64 must be a string")
    if image_base64:
        if len(image_base64.encode("utf-8")) > 2_500_000:
            raise HTTPException(status_code=413, detail="Media payload too large")
        try:
            decoded = base64.b64decode(image_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="Malformed base64 image")
        if len(decoded) > 2_000_000:
            raise HTTPException(status_code=413, detail="Media payload too large")
        allowed_mime_types = {"image/jpeg", "image/png", "image/webp", "image/gif"}
        if not isinstance(mime_type, str) or mime_type.lower() not in allowed_mime_types:
            raise HTTPException(status_code=400, detail="Unsupported or missing image MIME type")

    profile_payload = payload.get("profile")
    if not isinstance(profile_payload, dict):
        raise HTTPException(status_code=400, detail="profile must be an object")
    try:
        profile = UserProfile.model_validate(profile_payload)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid media profile")

    result = extract_constraints_from_media(
        image_base64=image_base64,
        mime_type=mime_type,
        caption=caption if isinstance(caption, str) else None,
        current_profile=profile,
    )
    owner_key = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    STATE_STORE.append_audit_event(
        owner_key,
        "media_constraints_parsed",
        {
            "mode": result.get("mode"),
            "has_image": bool(image_base64),
            "has_caption": bool(caption),
        },
        request.headers.get("X-Request-ID"),
    )
    return result


@app.get("/media/dishes/{dish_id}")
def get_dish_media(dish_id: str) -> dict[str, object]:
    dish = DISHES_BY_ID.get(dish_id)
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found")
    restaurant = RESTAURANTS_BY_ID.get(dish.restaurant_id)
    shielded = next(
        (
            item
            for item in SHIELDED_RESTAURANTS
            if item.id == dish.restaurant_id
        ),
        restaurant,
    )
    shielded_summary = None
    if shielded is not None:
        shielded_summary = {
            "id": shielded.id,
            "name": shielded.name,
            "city": shielded.city,
            "safe_description": shielded.safe_description,
            "injection_flags": shielded.injection_flags,
        }
    return {
        "dish_id": dish.id,
        "dish": dish.model_dump(),
        "media": resolve_dish_media(dish.id),
        "shielded_restaurant": shielded_summary,
    }


@app.get("/themes/cities")
def get_city_themes() -> dict[str, dict[str, object]]:
    return {
        city: dict(CITY_THEMES[city])
        for city in SUPPORTED_CITIES
    }
