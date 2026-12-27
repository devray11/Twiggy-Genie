import hashlib
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateStore:
    def __init__(self, db_path: str | None = None) -> None:
        resolved = db_path if db_path is not None else os.getenv("DB_PATH")
        if resolved is None:
            resolved = str(Path(__file__).resolve().with_name("twiggy_genie.db"))
        self.db_path = resolved
        self.lock = threading.RLock()
        self._memory_connection: sqlite3.Connection | None = None
        if resolved == ":memory:":
            self._memory_connection = sqlite3.connect(
                ":memory:",
                check_same_thread=False,
            )
        self._create_tables()

    def _connect(self) -> sqlite3.Connection:
        if self._memory_connection is not None:
            connection = self._memory_connection
        else:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def _create_tables(self) -> None:
        with self.lock:
            connection = self._connect()
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS carts (
                    cart_key TEXT PRIMARY KEY,
                    items_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_context (
                    session_key TEXT PRIMARY KEY,
                    context_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    user_scope TEXT NOT NULL,
                    status TEXT NOT NULL,
                    items_json TEXT NOT NULL,
                    subtotal INTEGER NOT NULL,
                    eta_minutes INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS double_confirm_tokens (
                    cart_key TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    idem_key TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    owner_key TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (idem_key, endpoint, owner_key)
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT,
                    owner_key TEXT,
                    event_type TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS order_status_history (
                    order_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    PRIMARY KEY (order_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS order_confirmations (
                    confirmation_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    cart_snapshot_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT,
                    name TEXT NOT NULL,
                    avatar_url TEXT NOT NULL DEFAULT '',
                    preferences_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS restaurants (
                    restaurant_id TEXT PRIMARY KEY,
                    restaurant_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dishes (
                    dish_id TEXT PRIMARY KEY,
                    dish_json TEXT NOT NULL
                );
                """
            )
            connection.commit()

    def create_order_confirmation(
        self,
        *,
        confirmation_id: str,
        user_id: str,
        cart_snapshot_hash: str,
        ttl_minutes: int,
    ) -> str:
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(minutes=ttl_minutes)).isoformat()
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO order_confirmations (
                    confirmation_id, user_id, cart_snapshot_hash,
                    created_at, expires_at, used
                ) VALUES (?, ?, ?, ?, ?, 0)
                """,
                (
                    confirmation_id,
                    user_id,
                    cart_snapshot_hash,
                    now.isoformat(),
                    expires_at,
                ),
            )
            connection.commit()
        return expires_at

    def consume_order_confirmation(
        self,
        *,
        confirmation_id: str,
        user_id: str,
        cart_snapshot_hash: str,
    ) -> str:
        now = datetime.now(timezone.utc)
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                """
                SELECT user_id, cart_snapshot_hash, expires_at, used
                FROM order_confirmations
                WHERE confirmation_id = ?
                """,
                (confirmation_id,),
            ).fetchone()
            if row is None:
                return "unknown_confirmation"
            if row["user_id"] != user_id:
                return "cross_user_confirmation"
            if int(row["used"]) != 0:
                return "confirmation_used"
            try:
                expires_at = datetime.fromisoformat(row["expires_at"])
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
            except ValueError:
                return "expired_confirmation"
            if expires_at <= now:
                return "expired_confirmation"
            if row["cart_snapshot_hash"] != cart_snapshot_hash:
                return "cart_changed"
            cursor = connection.execute(
                """
                UPDATE order_confirmations
                SET used = 1
                WHERE confirmation_id = ? AND used = 0
                """,
                (confirmation_id,),
            )
            connection.commit()
            return "consumed" if cursor.rowcount == 1 else "confirmation_used"

    def seed_catalog(
        self,
        restaurants: Iterable[Any],
        dishes: Iterable[Any],
    ) -> None:
        restaurant_rows = [
            (
                str(item.id),
                json.dumps(item.model_dump()),
            )
            for item in restaurants
        ]
        dish_rows = [
            (
                str(item.id),
                json.dumps(item.model_dump()),
            )
            for item in dishes
        ]
        with self.lock:
            connection = self._connect()
            connection.executemany(
                """
                INSERT INTO restaurants (restaurant_id, restaurant_json)
                VALUES (?, ?)
                ON CONFLICT(restaurant_id) DO UPDATE SET
                    restaurant_json = excluded.restaurant_json
                """,
                restaurant_rows,
            )
            connection.executemany(
                """
                INSERT INTO dishes (dish_id, dish_json)
                VALUES (?, ?)
                ON CONFLICT(dish_id) DO UPDATE SET
                    dish_json = excluded.dish_json
                """,
                dish_rows,
            )
            connection.commit()

    def catalog_counts(self) -> tuple[int, int]:
        with self.lock:
            connection = self._connect()
            restaurant_count = connection.execute(
                "SELECT COUNT(*) FROM restaurants"
            ).fetchone()[0]
            dish_count = connection.execute(
                "SELECT COUNT(*) FROM dishes"
            ).fetchone()[0]
        return int(restaurant_count), int(dish_count)

    def upsert_user(
        self,
        *,
        user_id: str,
        email: str,
        name: str,
        avatar_url: str,
        preferences: dict[str, Any],
        password_hash: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO users (
                    user_id, email, password_hash, name, avatar_url,
                    preferences_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    user_id = users.user_id,
                    password_hash = COALESCE(
                        excluded.password_hash,
                        users.password_hash
                    ),
                    name = excluded.name,
                    avatar_url = excluded.avatar_url,
                    preferences_json = excluded.preferences_json,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    email,
                    password_hash,
                    name,
                    avatar_url,
                    json.dumps(preferences),
                    now,
                    now,
                ),
            )
            connection.commit()
        return self.get_user_by_email(email) or {}

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        return self._user_from_row(row) if row is not None else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                "SELECT * FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return self._user_from_row(row) if row is not None else None

    def _user_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "email": row["email"],
            "password_hash": row["password_hash"],
            "name": row["name"],
            "avatar_url": row["avatar_url"],
            "preferences": json.loads(row["preferences_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def close(self) -> None:
        if self._memory_connection is not None:
            with self.lock:
                self._memory_connection.close()
                self._memory_connection = None

    def save_cart(self, cart_key: str, items: Iterable[Any]) -> None:
        serialized = []
        for item in items:
            if isinstance(item, dict):
                serialized.append(item)
            else:
                serialized.append(item.model_dump())
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO carts (cart_key, items_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cart_key) DO UPDATE SET
                    items_json = excluded.items_json,
                    updated_at = excluded.updated_at
                """,
                (cart_key, json.dumps(serialized), utc_now()),
            )
            connection.commit()

    def load_cart(self, cart_key: str) -> list[dict[str, Any]]:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                "SELECT items_json FROM carts WHERE cart_key = ?",
                (cart_key,),
            ).fetchone()
        if row is None:
            return []
        try:
            value = json.loads(row["items_json"])
            return value if isinstance(value, list) else []
        except json.JSONDecodeError:
            return []

    def get_cart(self, cart_key: str) -> list[dict[str, Any]]:
        return self.load_cart(cart_key)

    def clear_cart(self, cart_key: str) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute("DELETE FROM carts WHERE cart_key = ?", (cart_key,))
            connection.commit()

    def save_session_context(
        self,
        session_key: str,
        context: dict[str, Any],
    ) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO session_context (session_key, context_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_key) DO UPDATE SET
                    context_json = excluded.context_json,
                    updated_at = excluded.updated_at
                """,
                (session_key, json.dumps(context), utc_now()),
            )
            connection.commit()

    def load_session_context(self, session_key: str) -> dict[str, Any] | None:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                "SELECT context_json FROM session_context WHERE session_key = ?",
                (session_key,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row["context_json"])
            return value if isinstance(value, dict) else None
        except json.JSONDecodeError:
            return None

    def save_order(self, order: dict[str, Any]) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO orders (
                    order_id, user_scope, status, items_json,
                    subtotal, eta_minutes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(order_id) DO UPDATE SET
                    user_scope = excluded.user_scope,
                    status = excluded.status,
                    items_json = excluded.items_json,
                    subtotal = excluded.subtotal,
                    eta_minutes = excluded.eta_minutes,
                    created_at = excluded.created_at
                """,
                (
                    str(order["order_id"]),
                    str(order["user_scope"]),
                    str(order["status"]),
                    json.dumps(order["items"]),
                    int(order["subtotal"]),
                    int(order["eta_minutes"]),
                    str(order.get("created_at", utc_now())),
                ),
            )
            connection.commit()
            current_status = connection.execute(
                """
                SELECT status FROM order_status_history
                WHERE order_id = ?
                ORDER BY sequence DESC LIMIT 1
                """,
                (str(order["order_id"]),),
            ).fetchone()
            normalized_status = str(order["status"]).upper()
            if current_status is None or current_status["status"] != normalized_status:
                sequence_row = connection.execute(
                    """
                    SELECT COALESCE(MAX(sequence), 0) + 1
                    FROM order_status_history
                    WHERE order_id = ?
                    """,
                    (str(order["order_id"]),),
                ).fetchone()
                connection.execute(
                    """
                    INSERT INTO order_status_history (
                        order_id, sequence, status, timestamp
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        str(order["order_id"]),
                        int(sequence_row[0]),
                        normalized_status,
                        utc_now(),
                    ),
                )
                connection.commit()

    def _status_history(
        self,
        connection: sqlite3.Connection,
        order_id: str,
    ) -> list[dict[str, str]]:
        rows = connection.execute(
            """
            SELECT status, timestamp
            FROM order_status_history
            WHERE order_id = ?
            ORDER BY sequence
            """,
            (order_id,),
        ).fetchall()
        return [
            {"status": row["status"], "timestamp": row["timestamp"]}
            for row in rows
        ]

    def _order_from_row(
        self,
        row: sqlite3.Row,
        connection: sqlite3.Connection,
    ) -> dict[str, Any]:
        status_history = self._status_history(connection, row["order_id"])
        status = str(row["status"])
        return {
            "order_id": row["order_id"],
            "user_scope": row["user_scope"],
            "status": row["status"],
            "items": json.loads(row["items_json"]),
            "subtotal": row["subtotal"],
            "eta_minutes": row["eta_minutes"],
            "created_at": row["created_at"],
            "status_history": status_history,
            "lifecycle_status": status.upper(),
        }

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                "SELECT * FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
        return self._order_from_row(row, connection) if row is not None else None

    def list_orders(self, owner_key: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            connection = self._connect()
            if owner_key is None:
                rows = connection.execute(
                    "SELECT * FROM orders ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM orders WHERE user_scope = ? ORDER BY created_at DESC",
                    (owner_key,),
                ).fetchall()
        return [self._order_from_row(row, connection) for row in rows]

    def update_order(self, order_id: str, **changes: Any) -> dict[str, Any] | None:
        order = self.get_order(order_id)
        if order is None:
            return None
        order.update(changes)
        self.save_order(order)
        return order

    def issue_double_confirmation_token(
        self,
        cart_key: str,
        ttl_minutes: int = 15,
    ) -> str:
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = (
            datetime.now(timezone.utc) + timedelta(minutes=max(0, ttl_minutes))
        ).isoformat()
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO double_confirm_tokens (
                    cart_key, token_hash, expires_at, consumed
                ) VALUES (?, ?, ?, 0)
                ON CONFLICT(cart_key) DO UPDATE SET
                    token_hash = excluded.token_hash,
                    expires_at = excluded.expires_at,
                    consumed = 0
                """,
                (cart_key, token_hash, expires_at),
            )
            connection.commit()
        return token

    def clear_double_confirmation_token(self, cart_key: str) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute(
                "DELETE FROM double_confirm_tokens WHERE cart_key = ?",
                (cart_key,),
            )
            connection.commit()

    def consume_double_confirmation_token(
        self,
        cart_key: str,
        token: str,
    ) -> bool:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                """
                SELECT expires_at, consumed
                FROM double_confirm_tokens
                WHERE cart_key = ? AND token_hash = ?
                """,
                (cart_key, token_hash),
            ).fetchone()
            if row is None or int(row["consumed"]) != 0:
                return False
            try:
                expires_at = datetime.fromisoformat(row["expires_at"])
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
            except ValueError:
                return False
            if expires_at <= now:
                return False
            cursor = connection.execute(
                """
                UPDATE double_confirm_tokens
                SET consumed = 1
                WHERE cart_key = ? AND token_hash = ? AND consumed = 0
                """,
                (cart_key, token_hash),
            )
            connection.commit()
            return cursor.rowcount == 1

    def issue_double_confirm_token(
        self,
        cart_key: str,
        ttl_minutes: int = 15,
    ) -> str:
        return self.issue_double_confirmation_token(cart_key, ttl_minutes)

    def consume_double_confirm_token(
        self,
        cart_key: str,
        token: str,
    ) -> bool:
        return self.consume_double_confirmation_token(cart_key, token)

    def set_idempotency_response(
        self,
        idem_key: str,
        endpoint: str,
        owner_key: str,
        response: dict[str, Any],
    ) -> None:
        self.set_idempotent_response(idem_key, endpoint, owner_key, response)

    def get_idempotency_response(
        self,
        idem_key: str,
        endpoint: str,
        owner_key: str,
    ) -> dict[str, Any] | None:
        return self.get_idempotent_response(idem_key, endpoint, owner_key)

    def set_idempotent_response(
        self,
        idem_key: str,
        endpoint: str,
        owner_key: str,
        response: dict[str, Any],
    ) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO idempotency_keys (
                    idem_key, endpoint, owner_key, response_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(idem_key, endpoint, owner_key) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = excluded.created_at
                """,
                (
                    idem_key,
                    endpoint,
                    owner_key,
                    json.dumps(response),
                    utc_now(),
                ),
            )
            connection.commit()

    def get_idempotent_response(
        self,
        idem_key: str,
        endpoint: str,
        owner_key: str,
    ) -> dict[str, Any] | None:
        with self.lock:
            connection = self._connect()
            row = connection.execute(
                """
                SELECT response_json
                FROM idempotency_keys
                WHERE idem_key = ? AND endpoint = ? AND owner_key = ?
                """,
                (idem_key, endpoint, owner_key),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row["response_json"])
            return value if isinstance(value, dict) else None
        except json.JSONDecodeError:
            return None

    def append_audit_event(
        self,
        owner_key: str | None,
        event_type: str,
        detail: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        with self.lock:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO audit_events (
                    request_id, owner_key, event_type, detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    owner_key,
                    event_type,
                    json.dumps(detail or {}),
                    utc_now(),
                ),
            )
            connection.commit()

    def query_audit_events(
        self,
        owner_key: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self.lock:
            connection = self._connect()
            rows = connection.execute(
                """
                SELECT id, request_id, owner_key, event_type, detail_json, created_at
                FROM audit_events
                WHERE owner_key = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (owner_key, safe_limit),
            ).fetchall()
        events = []
        for row in rows:
            events.append(
                {
                    "id": row["id"],
                    "request_id": row["request_id"],
                    "owner_key": row["owner_key"],
                    "event_type": row["event_type"],
                    "detail": json.loads(row["detail_json"]),
                    "created_at": row["created_at"],
                }
            )
        return events

    def append_audit(
        self,
        owner_key: str | None,
        event_type: str,
        detail: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        self.append_audit_event(owner_key, event_type, detail, request_id)

    def query_audit(
        self,
        owner_key: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        return self.query_audit_events(owner_key, limit)
