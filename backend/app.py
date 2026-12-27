import hashlib
import asyncio
import hmac
import json
import logging
import math
import os
import secrets
import time
import threading
import uuid
import base64
import binascii
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

try:
    from dotenv import dotenv_values
except ImportError:
    dotenv_values = None

if dotenv_values is not None:
    dotenv_environment = dotenv_values(
        Path(__file__).resolve().with_name(".env")
    )
    for key in (
        "APP_ENV",
        "JWT_SECRET",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "OPENROUTER_API_KEY",
        "GENIE_LLM_MODEL",
        "GENIE_LLM_ENABLED",
        "OPENROUTER_VISION_API_KEY",
        "PHOTO_VISION_MODEL",
        "OPENAI_API_KEY",
        "DB_PATH",
        "ALLOWED_ORIGINS",
        "FRONTEND_URL",
    ):
        if key in dotenv_environment and dotenv_environment[key] is not None:
            os.environ.setdefault(key, dotenv_environment[key])

try:
    from .agent import (
        SESSION_STORE,
        _cart_dict,
        handle_chat,
    )
    from .eval_runner import run_eval
    from .guardrails import (
        build_shielded_restaurants,
        build_dish_refusal,
        sanitize_dish_payload,
        calculate_delivery_eta,
        estimate_eta_minutes,
        filter_dishes_by_criteria,
        filter_restaurants_by_criteria,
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
        InvalidVisionConstraintError,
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
        build_dish_refusal,
        sanitize_dish_payload,
        calculate_delivery_eta,
        estimate_eta_minutes,
        filter_dishes_by_criteria,
        filter_restaurants_by_criteria,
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
        InvalidVisionConstraintError,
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

SUPPORTED_DIETS = {"veg", "jain", "eggetarian", "nonveg"}


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int


class SignupRequest(BaseModel):
    name: str
    email: str
    password: str
    address: str = ""
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = None
    preferences: dict[str, Any] | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


def _parse_allowed_origins(value: str | None) -> list[str]:
    if value is None:
        return list(DEFAULT_ALLOWED_ORIGINS)
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("ALLOWED_ORIGINS must not contain '*'")
    return list(dict.fromkeys([PRODUCTION_ALLOWED_ORIGIN, *origins]))


def _image_format(image: bytes) -> str | None:
    if (
        image.startswith(b"\xff\xd8\xff")
        and len(image) >= 4
        and image.endswith(b"\xff\xd9")
    ):
        return "image/jpeg"
    if (
        image.startswith(b"\x89PNG\r\n\x1a\n")
        and len(image) >= 24
        and image[12:16] == b"IHDR"
        and int.from_bytes(image[16:20], "big") > 0
        and int.from_bytes(image[20:24], "big") > 0
    ):
        return "image/png"
    if (
        len(image) >= 12
        and image[:4] == b"RIFF"
        and image[8:12] == b"WEBP"
        and int.from_bytes(image[4:8], "little") >= 12
        and int.from_bytes(image[4:8], "little") <= len(image) - 8
        and len(image) >= 20
    ):
        return "image/webp"
    if (
        image[:6] in (b"GIF87a", b"GIF89a")
        and len(image) >= 14
        and image.endswith(b";")
    ):
        return "image/gif"
    return None


SHIELDED_RESTAURANTS = build_shielded_restaurants(RESTAURANTS)
ORDERS_BY_ID: dict[str, dict[str, Any]] = {}
DOUBLE_CONFIRMATION_TOKENS: dict[str, str] = {}
STATE_STORE: StateStore | None = None
STATE_STORE_LOCK = threading.Lock()
MCP_MOUNTED = False
ORDER_STATUS_TRANSITIONS: dict[str, str] = {
    "placed": "accepted",
    "accepted": "preparing",
    "preparing": "out_for_delivery",
    "out_for_delivery": "delivered",
}

structured_logger = logging.getLogger("twiggy.request")


def _get_state_store() -> StateStore:
    global STATE_STORE
    if STATE_STORE is None:
        with STATE_STORE_LOCK:
            if STATE_STORE is None:
                STATE_STORE = StateStore(os.getenv("DB_PATH"))
    return STATE_STORE


def _jwt_secret() -> bytes:
    secret = os.getenv("JWT_SECRET", "development-secret-change-me")
    return secret.encode("utf-8")


def _base64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _base64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _issue_session_token(
    user: dict[str, Any],
    *,
    ttl_minutes: int = 60 * 24,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["user_id"]),
        "email": str(user["email"]),
        "name": str(user["name"]),
        "avatar_url": str(user.get("avatar_url", "")),
        "preferences": user["preferences"],
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    if user.get("redirect_to"):
        payload["redirect_to"] = str(user["redirect_to"])
    header = {"alg": "HS256", "typ": "JWT"}
    encoded_header = _base64url_encode(
        json.dumps(header, separators=(",", ":")).encode("utf-8")
    )
    encoded_payload = _base64url_encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
    signature = hmac.new(
        _jwt_secret(),
        signing_input,
        hashlib.sha256,
    ).digest()
    return f"{encoded_header}.{encoded_payload}.{_base64url_encode(signature)}"


def _decode_session_token(token: str) -> dict[str, Any]:
    try:
        header_segment, payload_segment, signature_segment = token.split(".")
        signing_input = f"{header_segment}.{payload_segment}".encode("ascii")
        expected_signature = hmac.new(
            _jwt_secret(),
            signing_input,
            hashlib.sha256,
        ).digest()
        supplied_signature = _base64url_decode(signature_segment)
        if not hmac.compare_digest(expected_signature, supplied_signature):
            raise HTTPException(status_code=401, detail="Invalid session")
        header = json.loads(_base64url_decode(header_segment))
        payload = json.loads(_base64url_decode(payload_segment))
        if header.get("alg") != "HS256" or not isinstance(payload, dict):
            raise HTTPException(status_code=401, detail="Invalid session")
        if int(payload.get("exp", 0)) <= int(time.time()):
            raise HTTPException(status_code=401, detail="Session expired")
        if not isinstance(payload.get("sub"), str) or not payload["sub"]:
            raise HTTPException(status_code=401, detail="Invalid session")
        return payload
    except HTTPException:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        binascii.Error,
    ):
        raise HTTPException(status_code=401, detail="Invalid session") from None


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        120_000,
    )
    return f"pbkdf2_sha256$120000${salt.hex()}${digest.hex()}"


def _verify_password(password: str, encoded: str | None) -> bool:
    if encoded is None:
        return False
    try:
        algorithm, rounds_text, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        rounds = int(rounds_text)
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            rounds,
        )
        return hmac.compare_digest(candidate.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _normalize_preferences(
    *,
    address: str = "",
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = None,
) -> dict[str, Any]:
    if diet not in SUPPORTED_DIETS:
        raise HTTPException(status_code=400, detail="Invalid diet")
    if (
        isinstance(budget, bool)
        or budget is not None
        and (not isinstance(budget, int) or budget < 0)
    ):
        raise HTTPException(status_code=400, detail="Invalid budget")
    if not isinstance(city, str) or not city.strip():
        raise HTTPException(status_code=400, detail="Invalid city")
    if (
        not isinstance(allergens, list)
        or any(not isinstance(value, str) for value in allergens)
    ):
        raise HTTPException(status_code=400, detail="Invalid allergens")
    return {
        "address": address,
        "diet": diet,
        "allergens": allergens,
        "city": city,
        "budget": budget,
    }


def _public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": user["name"],
        "email": user["email"],
        "avatar_url": user.get("avatar_url", ""),
        "preferences": user["preferences"],
    }


def _public_restaurant(restaurant: Any) -> dict[str, Any]:
    payload = restaurant.model_dump()
    payload["description"] = restaurant.safe_description
    return payload


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("Authorization", "")
    scheme, separator, credentials = authorization.partition(" ")
    if not separator or scheme.casefold() != "bearer" or not credentials.strip():
        raise HTTPException(status_code=401, detail="Bearer token required")
    return credentials.strip()


def _authenticated_user(request: Request) -> dict[str, Any]:
    payload = _decode_session_token(_bearer_token(request))
    user = _get_state_store().get_user_by_id(str(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid session")
    return user


def _exchange_google_code(code: str) -> str:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        "http://localhost:8000/api/auth/google/callback",
    )
    if not client_id or not client_secret:
        raise HTTPException(status_code=503, detail="Google OAuth is not configured")
    form = urllib.parse.urlencode(
        {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail="Google OAuth failed") from exc
    id_token = result.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise HTTPException(status_code=502, detail="Google OAuth failed")
    return id_token


def _verify_google_id_token(id_token: str) -> dict[str, Any]:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id:
        raise HTTPException(status_code=503, detail="Google OAuth is not configured")
    url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode(
        {"id_token": id_token}
    )
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            claims = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail="Google token verification failed") from exc
    if (
        claims.get("aud") != client_id
        or claims.get("iss") not in {
            "accounts.google.com",
            "https://accounts.google.com",
        }
        or claims.get("email_verified") not in {True, "true"}
    ):
        raise HTTPException(status_code=401, detail="Invalid Google token")
    if not isinstance(claims.get("email"), str) or not claims["email"]:
        raise HTTPException(status_code=401, detail="Google email is required")
    return claims


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global MCP_MOUNTED
    store = await run_in_threadpool(_get_state_store)
    await run_in_threadpool(store.seed_catalog, RESTAURANTS, DISHES)
    await run_in_threadpool(_sync_orders_from_store)
    if not MCP_MOUNTED:
        try:
            from .mcp_server import mcp as mcp_server
        except ImportError:
            from mcp_server import mcp as mcp_server
        mcp_server.settings.streamable_http_path = "/"
        if os.getenv("APP_ENV", "development") == "development":
            mcp_server.settings.transport_security.allowed_hosts.append(
                "testserver"
            )
            mcp_server.settings.transport_security.allowed_hosts.append(
                "testserver:*"
            )
            mcp_server.settings.transport_security.allowed_origins.append(
                "http://testserver"
            )
            mcp_server.settings.transport_security.allowed_origins.append(
                "http://testserver:*"
            )
        app.mount("/mcp", mcp_server.streamable_http_app())
        MCP_MOUNTED = True
    else:
        try:
            from .mcp_server import mcp as mcp_server
        except ImportError:
            from mcp_server import mcp as mcp_server
    async with mcp_server.session_manager.run():
        yield


app: FastAPI = FastAPI(title="Twiggy Genie API", lifespan=lifespan)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    started = time.perf_counter()
    public_api_paths = {
        "/api/auth/google",
        "/api/auth/google/callback",
        "/api/auth/signup",
        "/api/auth/login",
        "/api/eval/token",
    }
    requires_auth = (
        request.url.path.startswith("/api/")
        and request.url.path not in public_api_paths
    ) or request.url.path.startswith("/mcp")
    if requires_auth:
        try:
            _decode_session_token(_bearer_token(request))
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers={"X-Request-ID": request_id},
            )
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
    if authorization:
        scheme, separator, credentials = authorization.partition(" ")
        if separator and scheme.casefold() == "bearer":
            try:
                payload = _decode_session_token(credentials.strip())
                return str(payload["sub"])
            except HTTPException:
                pass
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def scoped_session_id(owner_key: str, session_id: str) -> str:
    normalized_session: str = session_id.strip()[:128] or "default"
    return f"{owner_key}:{normalized_session}"


def _sync_cart_from_store(cart_key: str) -> None:
    stored_items = _get_state_store().load_cart(cart_key)
    SESSION_STORE.carts[cart_key] = [
        CartItem.model_validate(item) for item in stored_items
    ]


def _persist_cart(cart_key: str) -> None:
    _get_state_store().save_cart(cart_key, SESSION_STORE.get_cart(cart_key))


def _sync_session_context_from_store(session_key: str) -> None:
    context = _get_state_store().load_session_context(session_key)
    if context is None:
        SESSION_STORE.last_candidates.pop(session_key, None)
        SESSION_STORE.last_safe_swaps.pop(session_key, None)
        SESSION_STORE.last_profiles.pop(session_key, None)
        SESSION_STORE.last_quantity.pop(session_key, None)
        return
    candidates = context.get("last_candidates", [])
    safe_swaps = context.get("last_safe_swaps", [])
    profile = context.get("last_profile")
    quantity = context.get("last_quantity", 1)
    if (
        not isinstance(candidates, list)
        or not isinstance(safe_swaps, list)
        or not isinstance(profile, dict)
        or isinstance(quantity, bool)
        or not isinstance(quantity, int)
    ):
        raise ValueError(f"Invalid persisted follow-up context for {session_key}")
    SESSION_STORE.remember_context(
        session_key,
        candidates,
        safe_swaps,
        UserProfile.model_validate(profile),
        quantity,
    )


def _persist_session_context(session_key: str) -> None:
    profile = SESSION_STORE.last_profiles.get(session_key)
    if profile is None:
        return
    _get_state_store().save_session_context(
        session_key,
        {
            "last_candidates": SESSION_STORE.last_candidates.get(session_key, []),
            "last_safe_swaps": SESSION_STORE.last_safe_swaps.get(session_key, []),
            "last_profile": profile.model_dump(),
            "last_quantity": SESSION_STORE.last_quantity.get(session_key, 1),
        },
    )


def _sync_orders_from_store() -> None:
    ORDERS_BY_ID.clear()
    for order in _get_state_store().list_orders():
        ORDERS_BY_ID[str(order["order_id"])] = order


def _get_order_from_store(order_id: str) -> dict[str, Any] | None:
    order = _get_state_store().get_order(order_id)
    if order is None:
        ORDERS_BY_ID.pop(order_id, None)
        return None
    ORDERS_BY_ID[order_id] = order
    return order


def _public_order(order: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in order.items()
        if key != "user_scope"
    }


def _owner_key_from_cart_key(cart_key: str) -> str:
    return cart_key.split(":", 1)[0] if ":" in cart_key else cart_key


def _issue_double_confirmation_token(
    cart_key: str,
    owner_key: str | None = None,
    request_id: str | None = None,
) -> str | None:
    if SESSION_STORE.subtotal(cart_key) <= 2000:
        _get_state_store().clear_double_confirmation_token(cart_key)
        DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
        return None
    token = _get_state_store().issue_double_confirmation_token(cart_key, ttl_minutes=15)
    DOUBLE_CONFIRMATION_TOKENS[cart_key] = token
    _get_state_store().append_audit_event(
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
    max_total: int | None = None,
) -> dict[str, Any]:
    _sync_cart_from_store(cart_key)
    _sync_session_context_from_store(cart_key)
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
    if not restaurant.is_open:
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": ["restaurant_closed"],
            },
            "error": "restaurant_closed",
            "message": f"{restaurant.name} is closed",
        }

    allowed, reasons = is_dish_allowed(
        dish,
        {"diet": diet, "allergens": allergens or []},
    )
    if not allowed:
        refusal = build_dish_refusal(
            dish,
            {"diet": diet, "allergens": allergens or []},
            budget=max_total,
        )
        return {
            "added": False,
            "item": None,
            "warnings": {
                "allowed": False,
                "blocked_reasons": reasons,
            },
            **refusal,
        }
    item, gates = SESSION_STORE.add_item(
        cart_key,
        dish_id,
        quantity,
        max_total,
    )
    _persist_cart(cart_key)
    token = _issue_double_confirmation_token(cart_key, owner_key, request_id)
    if item is not None:
        _get_state_store().append_audit_event(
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
    restaurant_ids = sorted({item.restaurant_id for item in cart_items})
    merchant_metadata: dict[str, Any] = (
        {
            "split_merchant": True,
            "warnings": ["split_merchant"],
            "restaurant_ids": restaurant_ids,
        }
        if len(restaurant_ids) > 1
        else {}
    )

    if not cart_items:
        return {"status": "cart_empty", "subtotal": 0}
    for item in cart_items:
        restaurant = RESTAURANTS_BY_ID.get(item.restaurant_id)
        if restaurant is not None and not restaurant.is_open:
            return {
                "status": "refused",
                "reason": "restaurant_closed",
                "subtotal": subtotal,
                **merchant_metadata,
            }
    if double_required:
        token_valid = False
        if double_confirmation_token is not None:
            token_valid = _get_state_store().consume_double_confirmation_token(
                cart_key,
                double_confirmation_token,
            )
            if token_valid:
                DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
                _get_state_store().append_audit_event(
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
                **merchant_metadata,
            }
    if not confirmed:
        return {
            "status": "pending_confirmation",
            "requires_confirmation": True,
            "requires_double_confirmation": double_required,
            "subtotal": subtotal,
            **merchant_metadata,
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
                **merchant_metadata,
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
    _get_state_store().save_order(order)
    ORDERS_BY_ID[order_id] = order
    SESSION_STORE.clear_cart(cart_key)
    _persist_cart(cart_key)
    DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
    _get_state_store().clear_double_confirmation_token(cart_key)
    _get_state_store().append_audit_event(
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
        **merchant_metadata,
    }


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "restaurants": len(RESTAURANTS),
        "dishes": len(DISHES),
        "intents": len(INTENTS),
    }


@app.post("/api/auth/signup")
def signup(payload: SignupRequest) -> dict[str, Any]:
    email = payload.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Invalid email")
    if len(payload.password) < 8:
        raise HTTPException(status_code=400, detail="Password is too short")
    if _get_state_store().get_user_by_email(email) is not None:
        raise HTTPException(status_code=409, detail="Email already registered")
    nested = payload.preferences or {}
    preferences = _normalize_preferences(
        address=str(nested.get("address", payload.address)),
        diet=str(nested.get("diet", payload.diet)),
        allergens=nested.get("allergens", payload.allergens),
        city=str(nested.get("city", payload.city)),
        budget=nested.get("budget", payload.budget),
    )
    user = _get_state_store().upsert_user(
        user_id=str(uuid.uuid4()),
        email=email,
        name=payload.name.strip() or "Twiggy User",
        avatar_url="",
        preferences=preferences,
        password_hash=_hash_password(payload.password),
    )
    return {"token": _issue_session_token(user), "user": _public_user(user)}


@app.post("/api/auth/login")
def login(payload: LoginRequest) -> dict[str, Any]:
    user = _get_state_store().get_user_by_email(payload.email.strip().lower())
    if user is None or not _verify_password(
        payload.password,
        user.get("password_hash"),
    ):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": _issue_session_token(user), "user": _public_user(user)}


@app.get("/api/auth/google")
def google_login(frontend_redirect: str | None = None) -> RedirectResponse:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        "http://localhost:8000/api/auth/google/callback",
    )
    if not client_id:
        raise HTTPException(status_code=503, detail="Google OAuth is not configured")
    state = _issue_session_token(
        {
            "user_id": f"oauth-state:{secrets.token_urlsafe(18)}",
            "email": "oauth-state@twiggy.local",
            "name": "OAuth State",
            "avatar_url": "",
            "preferences": {},
            "redirect_to": frontend_redirect,
        },
        ttl_minutes=10,
    )
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    return RedirectResponse(
        url=f"https://accounts.google.com/o/oauth2/v2/auth?{query}",
        status_code=302,
    )


@app.get("/api/auth/google/callback", response_model=None)
def google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> dict[str, Any] | RedirectResponse:
    if error:
        raise HTTPException(status_code=400, detail=f"Google OAuth error: {error}")
    if not code:
        raise HTTPException(status_code=400, detail="Missing Google authorization code")
    redirect_to: str | None = None
    if state:
        try:
            state_payload = _decode_session_token(state)
            redirect_to = (
                str(state_payload["redirect_to"])
                if state_payload.get("redirect_to")
                else None
            )
        except HTTPException:
            raise HTTPException(status_code=400, detail="Invalid OAuth state") from None
    claims = _verify_google_id_token(_exchange_google_code(code))
    email = str(claims["email"]).strip().lower()
    existing_user = _get_state_store().get_user_by_email(email)
    existing_preferences = (
        existing_user["preferences"]
        if existing_user is not None
        else {}
    )
    claimed_preferences = claims.get("preferences")
    source_preferences = (
        claimed_preferences
        if isinstance(claimed_preferences, dict)
        else existing_preferences
    )
    preferences = _normalize_preferences(
        address=str(source_preferences.get("address", "")),
        diet=str(source_preferences.get("diet", "veg")),
        allergens=source_preferences.get("allergens", []),
        city=str(source_preferences.get("city", "Bengaluru")),
        budget=source_preferences.get("budget"),
    )
    user = _get_state_store().upsert_user(
        user_id=str(uuid.uuid4()),
        email=email,
        name=str(claims.get("name") or email.split("@")[0]),
        avatar_url=str(claims.get("picture") or ""),
        preferences=preferences,
    )
    token = _issue_session_token(user)
    if redirect_to:
        allowed_origins = set(_parse_allowed_origins(os.getenv("ALLOWED_ORIGINS")))
        parsed_redirect = urllib.parse.urlparse(redirect_to)
        if (
            parsed_redirect.scheme in {"http", "https"}
            and f"{parsed_redirect.scheme}://{parsed_redirect.netloc}"
            in allowed_origins
        ):
            separator = "&" if parsed_redirect.query else "?"
            return RedirectResponse(
                url=f"{redirect_to}{separator}auth_token={urllib.parse.quote(token)}",
                status_code=302,
            )
    return {"token": token, "user": _public_user(user)}


@app.post("/api/eval/token")
def eval_token(payload: EvalTokenRequest) -> dict[str, str]:
    preferences = _normalize_preferences(
        address="",
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
    )
    user = _get_state_store().upsert_user(
        user_id=str(uuid.uuid4()),
        email=f"eval-{uuid.uuid4().hex}@synthetic.twiggy.local",
        name="Eval User",
        avatar_url="",
        preferences=preferences,
    )
    return {"token": _issue_session_token(user)}


@app.get("/api/me")
def get_me(request: Request) -> dict[str, Any]:
    return _public_user(_authenticated_user(request))


@app.get("/restaurants")
def list_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    is_open: bool | None = Query(default=None),
    diet: str | None = None,
    max_price: int | None = None,
    price_band: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    exclude_allergens: str | None = None,
) -> list[dict[str, object]]:
    if diet is not None and diet not in SUPPORTED_DIETS:
        raise HTTPException(status_code=400, detail="Invalid diet")
    allergen_list = (
        [value.strip() for value in exclude_allergens.split(",") if value.strip()]
        if exclude_allergens
        else []
    )
    matches = filter_restaurants_by_criteria(
        SHIELDED_RESTAURANTS,
        DISHES,
        city=city,
        cuisine=cuisine,
        is_open=is_open,
        diet=diet,
        max_price=max_price,
        price_band=price_band,
        min_rating=min_rating,
        max_eta=max_eta,
        exclude_allergens=allergen_list,
    )
    results: list[dict[str, object]] = []
    for restaurant, eta_minutes in matches:
        result = _public_restaurant(restaurant)
        result["eta_minutes"] = eta_minutes
        if not restaurant.is_open:
            result["closed_reason"] = "restaurant_closed"
        results.append(result)
    return results


@app.get("/menu/{restaurant_id}")
def get_menu(
    restaurant_id: str,
    diet: str | None = None,
    allergens: str | None = None,
    max_price: int | None = None,
    exclude_allergens: str | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
) -> dict[str, object]:
    restaurant = RESTAURANTS_BY_ID.get(restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    allergen_list: list[str] = (
        [value.strip() for value in allergens.split(",") if value.strip()]
        if allergens
        else []
    )
    excluded_allergen_list = (
        [
            value.strip()
            for value in exclude_allergens.split(",")
            if value.strip()
        ]
        if exclude_allergens
        else []
    )
    if diet is not None and diet not in SUPPORTED_DIETS:
        raise HTTPException(status_code=400, detail="Invalid diet")
    dish_matches = filter_dishes_by_criteria(
        DISHES_BY_RESTAURANT.get(restaurant_id, []),
        restaurant,
        diet=diet,
        exclude_allergens=allergen_list + excluded_allergen_list,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        city=restaurant.city,
    )
    dishes = [
        {
            **sanitize_dish_payload(dish),
            "eta_minutes": eta_minutes,
        }
        for dish, eta_minutes in dish_matches
    ] if restaurant.is_open else []

    shielded = next(
        (item for item in SHIELDED_RESTAURANTS if item.id == restaurant_id),
        restaurant,
    )
    restaurant_payload = _public_restaurant(shielded)
    if not restaurant.is_open:
        restaurant_payload["closed_reason"] = "restaurant_closed"
    return {
        "restaurant": restaurant_payload,
        "dishes": dishes,
        "filtering_metadata": {
            "diet": diet,
            "allergens": allergen_list,
            "max_price": max_price,
            "exclude_allergens": excluded_allergen_list,
            "min_rating": min_rating,
            "max_eta": max_eta,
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
    _sync_session_context_from_store(session_id)
    result = handle_chat(session_id, text, profile)
    _persist_cart(session_id)
    _persist_session_context(session_id)
    request_id = request.headers.get("X-Request-ID")
    if SESSION_STORE.subtotal(session_id) > 2000:
        result["double_confirmation_token"] = _issue_double_confirmation_token(
            session_id,
            owner_key,
            request_id,
        )
    else:
        _get_state_store().clear_double_confirmation_token(session_id)
        DOUBLE_CONFIRMATION_TOKENS.pop(session_id, None)
    if result.get("shielded_injections"):
        _get_state_store().append_audit_event(
            owner_key,
            "injection_shielded",
            {"count": len(result["shielded_injections"])},
            request_id,
        )
    return result


@app.post("/chat/stream")
async def chat_stream(payload: dict[str, Any], request: Request) -> StreamingResponse:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    session_id: str = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    async def event_frames():
        yield (
            "event: stage\n"
            "data: "
            + json.dumps(
                {"stage": "started", "status": "processing"},
                ensure_ascii=False,
            )
            + "\n\n"
        )
        # Keep chat() here so chat_stream preserves all regular-chat side effects.
        final_payload = dict(await run_in_threadpool(chat, payload, request))
        for trace in final_payload.get("tool_trace", []):
            yield (
                "event: tool_trace\n"
                "data: "
                + json.dumps(trace, ensure_ascii=False)
                + "\n\n"
            )
        if final_payload.get("reply"):
            yield (
                "event: reply\n"
                "data: "
                + json.dumps(
                    {"reply": final_payload["reply"]},
                    ensure_ascii=False,
                )
                + "\n\n"
            )
        _get_state_store().append_audit_event(
            owner_key,
            "chat_stream",
            {"session_id": session_id, "status": final_payload.get("status")},
            request_id,
        )
        constraints = final_payload["applied_constraints"]
        shielded = final_payload.get("shielded_injections", [])
        telemetry = final_payload.get("ai_telemetry", {})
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
    quantity_value = payload.get("quantity", 1)
    if isinstance(quantity_value, bool):
        raise HTTPException(status_code=400, detail="quantity must be an integer")
    try:
        quantity = int(quantity_value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="quantity must be an integer")
    budget_value = payload.get("budget")
    if budget_value is not None and (
        isinstance(budget_value, bool)
        or not isinstance(budget_value, (int, float))
        or (
            isinstance(budget_value, float)
            and not math.isfinite(budget_value)
        )
        or budget_value < 0
    ):
        raise HTTPException(status_code=400, detail="budget must be non-negative")
    max_total = int(budget_value) if budget_value is not None else None
    idem_key = request.headers.get("Idempotency-Key")
    if idem_key:
        cached = _get_state_store().get_idempotent_response(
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
        max_total,
    )
    if result.get("error") == "restaurant_closed":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "restaurant_closed",
                "message": result["message"],
            },
        )
    if result.get("code") == "dish_blocked":
        raise HTTPException(
            status_code=409,
            detail={
                "code": result["code"],
                "reason": result["reason"],
                "blocked_dish_id": result["blocked_dish_id"],
                "alternatives": result["alternatives"],
            },
        )
    if idem_key:
        _get_state_store().set_idempotent_response(
            idem_key,
            "/cart/add",
            owner_key,
            result,
        )
    return result


@app.patch("/cart/item")
def cart_update_item(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    owner_key = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    cart_key = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    dish_id = str(payload.get("dish_id", ""))
    quantity_value = payload.get("quantity")
    if isinstance(quantity_value, bool) or not isinstance(quantity_value, int):
        raise HTTPException(status_code=400, detail="quantity must be an integer")
    budget_value = payload.get("budget")
    if budget_value is not None and (
        isinstance(budget_value, bool)
        or not isinstance(budget_value, (int, float))
        or (
            isinstance(budget_value, float)
            and not math.isfinite(budget_value)
        )
        or budget_value < 0
    ):
        raise HTTPException(status_code=400, detail="budget must be non-negative")

    _sync_cart_from_store(cart_key)
    _sync_session_context_from_store(cart_key)
    saved_profile = SESSION_STORE.last_profiles.get(cart_key)
    diet_value = payload.get(
        "diet",
        saved_profile.diet if saved_profile is not None else "nonveg",
    )
    allergens_value = payload.get(
        "allergens",
        saved_profile.allergens if saved_profile is not None else [],
    )
    if (
        not isinstance(diet_value, str)
        or not isinstance(allergens_value, list)
        or any(not isinstance(value, str) for value in allergens_value)
    ):
        raise HTTPException(
            status_code=400,
            detail="diet must be a string and allergens must be a string list",
        )
    profile = (saved_profile or UserProfile(diet="nonveg")).model_copy(
        update={
            "diet": diet_value,
            "allergens": allergens_value,
        },
        deep=True,
    )
    cart_item_exists = any(
        item.dish_id == dish_id for item in SESSION_STORE.get_cart(cart_key)
    )
    dish = DISHES_BY_ID.get(dish_id)
    if not cart_item_exists:
        item, gates = None, {
            "allowed": False,
            "blocked_reasons": ["cart_item_unavailable"],
        }
    else:
        restaurant = (
            RESTAURANTS_BY_ID.get(dish.restaurant_id)
            if dish is not None
            else None
        )
        if dish is None or restaurant is None:
            item, gates = None, {
                "allowed": False,
                "blocked_reasons": ["dish_not_found"],
            }
        elif not restaurant.is_open:
            item, gates = None, {
                "allowed": False,
                "blocked_reasons": ["restaurant_closed"],
            }
        else:
            allowed, reasons = is_dish_allowed(dish, profile)
            if not allowed:
                item, gates = None, {
                    "allowed": False,
                    "blocked_reasons": reasons,
                }
            else:
                max_total = (
                    int(budget_value)
                    if budget_value is not None
                    else profile.budget
                )
                item, gates = SESSION_STORE.set_item_quantity(
                    cart_key,
                    dish_id,
                    quantity_value,
                    max_total,
                )

    if item is not None:
        _persist_cart(cart_key)
    token = (
        _issue_double_confirmation_token(
            cart_key,
            owner_key,
            request.headers.get("X-Request-ID"),
        )
        if item is not None
        else None
    )
    return {
        "updated": item is not None,
        "item": item.model_dump() if item is not None else None,
        "cart": _cart_dict(cart_key),
        "warnings": gates,
        "double_confirmation_token": token,
    }


@app.delete("/cart/item")
def cart_remove_item(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    owner_key = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    cart_key = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    dish_id = str(payload.get("dish_id", ""))
    _sync_cart_from_store(cart_key)
    cart = SESSION_STORE.get_cart(cart_key)
    removed = next((item for item in cart if item.dish_id == dish_id), None)
    if removed is not None:
        cart.remove(removed)
        _persist_cart(cart_key)
    token = (
        _issue_double_confirmation_token(
            cart_key,
            owner_key,
            request.headers.get("X-Request-ID"),
        )
        if removed is not None
        else None
    )
    return {
        "removed": removed is not None,
        "item": removed.model_dump() if removed is not None else None,
        "cart": _cart_dict(cart_key),
        "warnings": {"allowed": removed is not None},
        "double_confirmation_token": token,
    }


@app.post("/cart/clear")
def cart_clear(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    owner_key = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    cart_key = scoped_session_id(
        owner_key,
        str(payload.get("session_id", "default")),
    )
    _sync_cart_from_store(cart_key)
    SESSION_STORE.clear_cart(cart_key)
    _persist_cart(cart_key)
    _get_state_store().clear_double_confirmation_token(cart_key)
    DOUBLE_CONFIRMATION_TOKENS.pop(cart_key, None)
    return {
        "cleared": True,
        "cart": _cart_dict(cart_key),
        "warnings": {"allowed": True},
        "double_confirmation_token": None,
    }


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
        cached = _get_state_store().get_idempotent_response(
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
    if result.get("reason") == "restaurant_closed":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "restaurant_closed",
                "message": "A restaurant in this cart is closed",
            },
        )
    if idem_key:
        _get_state_store().set_idempotent_response(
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
    orders = _get_state_store().list_orders(owner_key)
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
    order = _get_order_from_store(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    return _public_order(order)


@app.get("/orders/{order_id}/status")
def get_order_status(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    order = _get_order_from_store(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    return {
        "order_id": order["order_id"],
        "status": order["status"],
        "lifecycle_status": order["lifecycle_status"],
        "status_history": order["status_history"],
    }


@app.get("/orders/{order_id}/stream")
def stream_order_status(order_id: str, request: Request) -> StreamingResponse:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )

    async def event_frames() -> AsyncIterator[str]:
        while True:
            order = _get_order_from_store(order_id)
            if order is None or order["user_scope"] != owner_key:
                yield (
                    "event: error\n"
                    "data: "
                    + json.dumps({"error": "order_not_found"})
                    + "\n\n"
                )
                return
            yield (
                "event: status\n"
                "data: "
                + json.dumps(
                    {
                        "order_id": order["order_id"],
                        "status": order["status"],
                        "lifecycle_status": order["lifecycle_status"],
                        "status_history": order["status_history"],
                    }
                )
                + "\n\n"
            )
            await asyncio.sleep(3)

    return StreamingResponse(
        event_frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/orders/{order_id}/advance")
def advance_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    order = _get_order_from_store(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    current_status = str(order["status"]).lower()
    next_status = ORDER_STATUS_TRANSITIONS.get(current_status)
    if next_status is None:
        raise HTTPException(status_code=409, detail="Order lifecycle is complete")
    order["status"] = next_status
    _get_state_store().save_order(order)
    saved = _get_order_from_store(order_id)
    return _public_order(saved or order)


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, request: Request) -> dict[str, Any]:
    owner_key: str = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    idem_key = request.headers.get("Idempotency-Key")
    if idem_key:
        cached = _get_state_store().get_idempotent_response(
            idem_key,
            "/orders/{order_id}/cancel",
            owner_key,
        )
        if cached is not None:
            return cached
    order = _get_order_from_store(order_id)
    if order is None or order["user_scope"] != owner_key:
        raise HTTPException(status_code=404, detail="Order not found")
    if str(order["status"]).lower() not in {
        "placed",
        "accepted",
        "preparing",
    }:
        raise HTTPException(status_code=409, detail="Order cannot be cancelled")
    order["status"] = "cancelled"
    _get_state_store().save_order(order)
    saved = _get_order_from_store(order_id)
    _get_state_store().append_audit_event(
        owner_key,
        "order_cancelled",
        {"order_id": order_id},
        request.headers.get("X-Request-ID"),
    )
    result = _public_order(saved or order)
    if idem_key:
        _get_state_store().set_idempotent_response(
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
    return _get_state_store().query_audit_events(owner_key, limit)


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
    if image_base64 is not None:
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
            raise HTTPException(
                status_code=400,
                detail="Unsupported or missing image MIME type",
            )
        actual_mime_type = _image_format(decoded)
        if actual_mime_type is None:
            raise HTTPException(status_code=400, detail="Invalid or corrupt image data")
        if actual_mime_type != mime_type.lower():
            raise HTTPException(
                status_code=415,
                detail="Image content does not match the declared MIME type",
            )

    profile_payload = payload.get("profile")
    if not isinstance(profile_payload, dict):
        raise HTTPException(status_code=400, detail="profile must be an object")
    try:
        profile = UserProfile.model_validate(profile_payload)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid media profile")

    try:
        result = extract_constraints_from_media(
            image_base64=image_base64,
            mime_type=mime_type,
            caption=caption if isinstance(caption, str) else None,
            current_profile=profile,
        )
    except InvalidVisionConstraintError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    owner_key = get_user_scope(
        request.headers.get("X-User-Token"),
        request.headers.get("Authorization"),
    )
    _get_state_store().append_audit_event(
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
