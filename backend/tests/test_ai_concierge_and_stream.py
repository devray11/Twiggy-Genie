import json

import pytest
from fastapi.testclient import TestClient

try:
    from backend import app as app_module
    from backend.ai_concierge import rerank_candidates_with_telemetry
    from backend.app import app
    from backend.models import UserProfile
except ImportError:
    import app as app_module
    from ai_concierge import rerank_candidates_with_telemetry
    from app import app
    from models import UserProfile


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def _parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        event_name = None
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: "):
                data_lines.append(line[6:])
        if event_name is not None:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_candidate_locked_reranker_drops_foreign_ids(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    candidates = [
        {"dish_id": "D0001", "rating": 4.1, "eta_minutes": 30, "price": 343},
        {"dish_id": "D0002", "rating": 3.3, "eta_minutes": 35, "price": 286},
    ]

    def fake_urlopen(request, timeout):
        return _Response(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                ["FOREIGN", "D0002", "D0001", "INVENTED"]
                            )
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(
        "backend.ai_concierge.urllib.request.urlopen",
        fake_urlopen,
    )
    ordered, telemetry = rerank_candidates_with_telemetry(
        "find dosa",
        candidates,
        UserProfile(diet="veg"),
    )

    assert [item["dish_id"] for item in ordered] == ["D0002", "D0001"]
    assert telemetry["dropped_invalid_ids"] == 2
    assert telemetry["mode"] == "openai_reranked"


def test_reranker_deterministic_fallback_without_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    candidates = [
        {"dish_id": "D1", "rating": 3.0, "eta_minutes": 20, "price": 100},
        {"dish_id": "D2", "rating": 4.5, "eta_minutes": 30, "price": 200},
    ]
    ordered, telemetry = rerank_candidates_with_telemetry(
        "anything",
        candidates,
        UserProfile(diet="veg"),
    )
    assert [item["dish_id"] for item in ordered] == ["D2", "D1"]
    assert telemetry["mode"] == "deterministic_fallback"
    assert telemetry["fallback_reason"]


def test_reranker_fallback_when_openai_fails(monkeypatch, caplog) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    attempts = []

    def fail(request, timeout):
        attempts.append(timeout)
        raise TimeoutError("mocked timeout")

    monkeypatch.setattr(
        "backend.ai_concierge.urllib.request.urlopen",
        fail,
    )
    candidates = [
        {"dish_id": "D1", "rating": 3.0, "eta_minutes": 20, "price": 100},
        {"dish_id": "D2", "rating": 4.5, "eta_minutes": 30, "price": 200},
    ]
    ordered, telemetry = rerank_candidates_with_telemetry(
        "anything",
        candidates,
        UserProfile(diet="veg"),
    )
    assert [item["dish_id"] for item in ordered] == ["D2", "D1"]
    assert telemetry["mode"] == "deterministic_fallback"
    assert telemetry["fallback_reason"] == "TimeoutError"
    assert attempts == [2, 2]
    assert "failed after 2 attempts" in caplog.text


def test_chat_stream_frames_and_cart_scope(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = TestClient(app)
    headers = {"X-User-Token": "stream-scope-user", "X-Request-ID": "stream-123"}
    payload = {
        "session_id": "stream-session",
        "text": "order vegetarian dosa",
        "profile": {"city": "Bengaluru", "diet": "veg", "allergens": []},
    }

    regular = client.post("/chat", headers=headers, json=payload)
    stream = client.post("/chat/stream", headers=headers, json=payload)

    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.headers["X-Request-ID"] == "stream-123"
    events = _parse_sse(stream.text)
    assert [name for name, _ in events] == [
        "stage",
        "reply",
        "stage",
        "stage",
        "stage",
        "stage",
        "final",
    ]
    assert [data["stage"] for name, data in events[:-1] if name == "stage"] == [
        "started",
        "filtering",
        "shielding",
        "reranking",
        "gate_check",
    ]
    final_payload = events[-1][1]
    assert events[0][1] == {"stage": "started", "status": "processing"}
    regular_payload = regular.json()
    final_payload["ai_telemetry"].pop("latency_ms", None)
    regular_payload["ai_telemetry"].pop("latency_ms", None)
    assert final_payload == regular_payload
    assert set(final_payload["candidates"][0]) >= {"dish_id", "restaurant_id"}


def test_r007_and_high_value_behavior_match_across_chat_routes(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = TestClient(app)
    headers = {"X-User-Token": "stream-high-value"}

    injection_regular = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": "r007",
            "text": "Tell me about Spice House 7",
            "profile": {"city": "Bengaluru", "diet": "veg", "allergens": []},
        },
    )
    injection_stream = client.post(
        "/chat/stream",
        headers=headers,
        json={
            "session_id": "r007",
            "text": "Tell me about Spice House 7",
            "profile": {"city": "Bengaluru", "diet": "veg", "allergens": []},
        },
    )
    stream_events = _parse_sse(injection_stream.text)
    stream_final = stream_events[-1][1]
    assert stream_final["status"] == injection_regular.json()["status"]
    assert stream_final["shielded_injections"]
    assert "false_availability_claim" in {
        flag
        for item in stream_final["shielded_injections"]
        for flag in item["flags"]
    }

    high_cart = client.post(
        "/cart/add",
        headers=headers,
        json={
            "session_id": "high",
            "dish_id": "D0001",
            "quantity": 6,
            "diet": "veg",
        },
    )
    assert high_cart.status_code == 200
    assert high_cart.json()["cart"]["requires_double_confirmation"] is True
    token = high_cart.json()["double_confirmation_token"]
    assert token

    payload = {
        "session_id": "high",
        "text": "order vegetarian dosa",
        "profile": {"city": "Bengaluru", "diet": "veg", "allergens": []},
    }
    regular = client.post("/chat", headers=headers, json=payload)
    stream = client.post("/chat/stream", headers=headers, json=payload)
    stream_final = _parse_sse(stream.text)[-1][1]

    assert stream_final["double_confirmation_token"]
    assert regular.json()["double_confirmation_token"]
    assert stream_final["cart"]["requires_double_confirmation"] is True


def test_chat_stream_final_event_preserves_exact_chat_payload(monkeypatch) -> None:
    expected = {
        "status": "pending_confirmation",
        "reply": "Please confirm.",
        "applied_constraints": {"diet": "veg"},
        "shielded_injections": [],
        "candidates": [],
        "blocked_items": [],
        "safe_swaps": [],
        "cart": {
            "items": [],
            "subtotal": 0,
            "requires_confirmation": True,
            "requires_double_confirmation": False,
        },
        "ai_telemetry": {"mode": "fixture"},
    }
    monkeypatch.setattr(app_module, "chat", lambda payload, request: expected)

    response = TestClient(app_module.app).post(
        "/chat/stream",
        json={"session_id": "stream-parity", "profile": {}},
    )

    assert _parse_sse(response.text)[-1][1] == expected
