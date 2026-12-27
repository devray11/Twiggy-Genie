import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

try:
    from backend import app as app_module
    from backend.app import app
    from backend.storage import StateStore
except ImportError:
    import app as app_module
    from app import app
    from storage import StateStore


@pytest.fixture(autouse=True)
def isolate_app_store(tmp_path, monkeypatch):
    store = StateStore(str(tmp_path / "test.db"))
    monkeypatch.setattr(app_module, "STATE_STORE", store)
    app_module.ORDERS_BY_ID.clear()
    app_module.DOUBLE_CONFIRMATION_TOKENS.clear()
    yield
    store.close()


def test_app_import_does_not_initialize_sqlite(tmp_path) -> None:
    db_path = tmp_path / "deferred.db"
    env = os.environ.copy()
    env["DB_PATH"] = str(db_path)
    repository_root = Path(__file__).resolve().parents[2]

    subprocess.run(
        [sys.executable, "-c", "import backend.app"],
        cwd=repository_root,
        env=env,
        check=True,
        timeout=10,
    )

    assert not db_path.exists()


def test_order_and_cart_persistence_survive_fresh_store(tmp_path) -> None:
    db_path = str(tmp_path / "persistence.db")
    first = StateStore(db_path)
    first.save_cart(
        "owner:session",
        [{"dish_id": "D0001", "quantity": 2, "name": "Dosa"}],
    )
    first.save_order(
        {
            "order_id": "TG-PERSIST",
            "user_scope": "owner",
            "status": "placed",
            "items": [{"dish_id": "D0001", "quantity": 1}],
            "subtotal": 343,
            "eta_minutes": 30,
        }
    )

    fresh = StateStore(db_path)
    assert fresh.load_cart("owner:session")[0]["dish_id"] == "D0001"
    assert fresh.get_order("TG-PERSIST")["subtotal"] == 343
    assert fresh.list_orders("owner")[0]["order_id"] == "TG-PERSIST"


def test_followup_context_persists_with_cart_state(tmp_path) -> None:
    db_path = str(tmp_path / "context.db")
    first = StateStore(db_path)
    context = {
        "last_candidates": [{"dish_id": "D0001"}],
        "last_safe_swaps": [{"dish_id": "D0002"}],
        "last_profile": {"diet": "veg", "city": "Bengaluru"},
        "last_quantity": 2,
    }
    first.save_session_context("owner:session", context)

    fresh = StateStore(db_path)

    assert fresh.load_session_context("owner:session") == context


def test_catalog_seeding_is_idempotent() -> None:
    app_module.STATE_STORE.seed_catalog(app_module.RESTAURANTS, app_module.DISHES)
    app_module.STATE_STORE.seed_catalog(app_module.RESTAURANTS, app_module.DISHES)

    assert app_module.STATE_STORE.catalog_counts() == (120, 3000)


def test_order_lookup_refreshes_cache_from_sqlite() -> None:
    client = TestClient(app)
    owner = app_module.get_user_scope("order-cache-user")
    app_module.STATE_STORE.save_order(
        {
            "order_id": "TG-CACHE-REFRESH",
            "user_scope": owner,
            "status": "placed",
            "items": [],
            "subtotal": 0,
            "eta_minutes": 30,
        }
    )
    app_module.ORDERS_BY_ID.pop("TG-CACHE-REFRESH", None)

    response = client.get(
        "/orders/TG-CACHE-REFRESH",
        headers={"X-User-Token": "order-cache-user"},
    )

    assert response.status_code == 200
    assert response.json()["order_id"] == "TG-CACHE-REFRESH"
    assert app_module.ORDERS_BY_ID["TG-CACHE-REFRESH"]["status"] == "placed"

    app_module.STATE_STORE.update_order(
        "TG-CACHE-REFRESH",
        status="cancelled",
    )
    refreshed = client.get(
        "/orders/TG-CACHE-REFRESH",
        headers={"X-User-Token": "order-cache-user"},
    )
    assert refreshed.json()["status"] == "cancelled"
    assert app_module.ORDERS_BY_ID["TG-CACHE-REFRESH"]["status"] == "cancelled"


def test_idempotency_response_aliases_persist_across_fresh_store(tmp_path) -> None:
    db_path = str(tmp_path / "idempotency.db")
    first = StateStore(db_path)
    first.set_idempotency_response(
        "request-key",
        "/orders",
        "owner",
        {"order_id": "TG-IDEM"},
    )

    fresh = StateStore(db_path)
    assert fresh.get_idempotency_response(
        "request-key",
        "/orders",
        "owner",
    ) == {"order_id": "TG-IDEM"}


def test_confirm_idempotency_returns_same_order_id(monkeypatch) -> None:
    client = TestClient(app)
    headers = {"X-User-Token": "idem-user"}
    added = client.post(
        "/cart/add",
        headers=headers,
        json={"session_id": "idem-session", "dish_id": "D0001", "quantity": 6},
    )
    token = added.json()["double_confirmation_token"]
    assert token

    idem_headers = {**headers, "Idempotency-Key": "confirm-key"}
    payload = {
        "session_id": "idem-session",
        "confirmed": True,
        "double_confirmation_token": token,
    }
    first = client.post("/cart/confirm", headers=idem_headers, json=payload)
    second = client.post("/cart/confirm", headers=idem_headers, json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()
    assert second.json()["order_id"] == first.json()["order_id"]
    orders = client.get("/orders", headers=headers)
    assert len(orders.json()) == 1


def test_double_confirmation_token_replay_is_rejected(tmp_path) -> None:
    store = StateStore(str(tmp_path / "tokens.db"))
    token = store.issue_double_confirmation_token("cart-key", ttl_minutes=15)

    assert store.consume_double_confirmation_token("cart-key", token) is True
    assert store.consume_double_confirmation_token("cart-key", token) is False


def test_request_ids_and_audit_owner_isolation() -> None:
    client = TestClient(app)
    user_a = {"X-User-Token": "audit-a", "X-Request-ID": "known-request-id"}
    user_b = {"X-User-Token": "audit-b"}

    added = client.post(
        "/cart/add",
        headers=user_a,
        json={"session_id": "audit-session", "dish_id": "D0001", "quantity": 1},
    )
    assert added.headers["X-Request-ID"] == "known-request-id"

    generated = client.get("/health")
    assert generated.headers["X-Request-ID"]

    audit_a = client.get("/audit/recent", headers=user_a)
    audit_b = client.get("/audit/recent", headers=user_b)
    assert audit_a.status_code == 200
    assert audit_b.status_code == 200
    assert audit_a.json()
    assert audit_b.json() == []
    assert all(event["owner_key"] == app_module.get_user_scope("audit-a")
               for event in audit_a.json())


def test_allowed_origins_parsing(monkeypatch) -> None:
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    assert app_module._parse_allowed_origins(None) == [
        "https://twiggy-genie-devray11.vercel.app",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    monkeypatch.setenv(
        "ALLOWED_ORIGINS",
        "https://one.example, https://two.example ",
    )
    assert app_module._parse_allowed_origins(
        os.getenv("ALLOWED_ORIGINS")
    ) == [
        "https://twiggy-genie-devray11.vercel.app",
        "https://one.example",
        "https://two.example",
    ]
    with pytest.raises(ValueError, match="must not contain"):
        app_module._parse_allowed_origins("*")


def test_health_counts_reflect_seed_data(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "RESTAURANTS", [object(), object()])
    monkeypatch.setattr(app_module, "DISHES", [object()])
    monkeypatch.setattr(app_module, "INTENTS", [object(), object(), object()])

    assert app_module.health() == {
        "status": "ok",
        "restaurants": 2,
        "dishes": 1,
        "intents": 3,
    }


def test_get_orders_does_not_rebuild_order_index(monkeypatch) -> None:
    monkeypatch.setitem(
        app_module.ORDERS_BY_ID,
        "sentinel",
        {"order_id": "sentinel"},
    )

    response = TestClient(app).get("/orders")

    assert response.status_code == 200
    assert app_module.ORDERS_BY_ID["sentinel"] == {"order_id": "sentinel"}
