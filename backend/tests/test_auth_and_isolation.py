from fastapi.testclient import TestClient

try:
    from backend import app as app_module
    from backend.app import app
except ImportError:
    import app as app_module
    from app import app


def _eval_token(
    client: TestClient,
    *,
    diet: str = "veg",
    city: str = "Pune",
    budget: int = 500,
) -> str:
    response = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": ["peanut"],
            "city": city,
            "budget": budget,
        },
    )
    assert response.status_code == 200
    return response.json()["token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_eval_token_creates_exact_profile_and_bearer_auth() -> None:
    client = TestClient(app)
    token = _eval_token(client)

    response = client.get("/api/me", headers=_bearer(token))

    assert response.status_code == 200
    assert response.json() == {
        "name": "Eval User",
        "email": response.json()["email"],
        "avatar_url": "",
        "preferences": {
            "address": "",
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Pune",
            "budget": 500,
        },
    }
    assert response.json()["email"].startswith("eval-")


def test_standard_signup_and_login_return_bearer_session() -> None:
    client = TestClient(app)
    signup = client.post(
        "/api/auth/signup",
        json={
            "name": "Standard User",
            "email": "standard@example.com",
            "password": "password-123",
            "address": "Main Street",
            "diet": "jain",
            "allergens": ["milk"],
            "city": "Bengaluru",
            "budget": 750,
        },
    )
    assert signup.status_code == 200
    token = signup.json()["token"]
    assert client.get("/api/me", headers=_bearer(token)).status_code == 200

    login = client.post(
        "/api/auth/login",
        json={
            "email": "standard@example.com",
            "password": "password-123",
        },
    )
    assert login.status_code == 200
    assert client.get(
        "/api/me",
        headers=_bearer(login.json()["token"]),
    ).status_code == 200


def test_google_callback_upserts_profile_and_me(monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")
    monkeypatch.setattr(app_module, "_exchange_google_code", lambda _: "google-id-token")
    monkeypatch.setattr(
        app_module,
        "_verify_google_id_token",
        lambda _: {
            "email": "Google.User@example.com",
            "name": "Google User",
            "picture": "https://example.test/avatar.png",
            "email_verified": "true",
        },
    )
    client = TestClient(app)

    callback = client.get(
        "/api/auth/google/callback",
        params={"code": "authorization-code"},
    )

    assert callback.status_code == 200
    token = callback.json()["token"]
    profile = client.get("/api/me", headers=_bearer(token))
    assert profile.status_code == 200
    assert profile.json() == {
        "name": "Google User",
        "email": "google.user@example.com",
        "avatar_url": "https://example.test/avatar.png",
        "preferences": {
            "address": "",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": None,
        },
    }


def test_cross_user_cart_order_and_confirmation_token_isolation() -> None:
    client = TestClient(app)
    token_a = _eval_token(client, city="Delhi", budget=1000)
    token_b = _eval_token(client, city="Mumbai", budget=1000)
    headers_a = _bearer(token_a)
    headers_b = _bearer(token_b)

    added_a = client.post(
        "/cart/add",
        headers=headers_a,
        json={
            "session_id": "shared-session",
            "dish_id": "D0001",
            "quantity": 6,
        },
    )
    assert added_a.status_code == 200
    confirmation_a = added_a.json()["double_confirmation_token"]

    cross_cart = client.get(
        "/cart",
        headers=headers_b,
        params={"session_id": "shared-session"},
    )
    assert cross_cart.status_code == 200
    assert cross_cart.json()["items"] == []

    cross_modify = client.patch(
        "/cart/item",
        headers=headers_b,
        json={
            "session_id": "shared-session",
            "dish_id": "D0001",
            "quantity": 1,
        },
    )
    assert cross_modify.json()["updated"] is False

    added_b = client.post(
        "/cart/add",
        headers=headers_b,
        json={
            "session_id": "shared-session",
            "dish_id": "D0001",
            "quantity": 6,
        },
    )
    assert added_b.status_code == 200
    cross_confirm = client.post(
        "/cart/confirm",
        headers=headers_b,
        json={
            "session_id": "shared-session",
            "confirmed": True,
            "double_confirmation_token": confirmation_a,
        },
    )
    assert cross_confirm.json()["status"] == "needs_double_confirmation"

    confirmation_b = added_b.json()["double_confirmation_token"]
    placed_b = client.post(
        "/cart/confirm",
        headers=headers_b,
        json={
            "session_id": "shared-session",
            "confirmed": True,
            "double_confirmation_token": confirmation_b,
        },
    )
    assert placed_b.status_code == 200
    order_b = placed_b.json()["order_id"]

    placed_a = client.post(
        "/cart/confirm",
        headers=headers_a,
        json={
            "session_id": "shared-session",
            "confirmed": True,
            "double_confirmation_token": confirmation_a,
        },
    )
    assert placed_a.status_code == 200
    order_a = placed_a.json()["order_id"]

    assert client.get(
        f"/orders/{order_a}",
        headers=headers_b,
    ).status_code == 404
    assert client.post(
        f"/orders/{order_a}/cancel",
        headers=headers_b,
    ).status_code == 404
    assert client.get(
        f"/orders/{order_b}",
        headers=headers_a,
    ).status_code == 404
