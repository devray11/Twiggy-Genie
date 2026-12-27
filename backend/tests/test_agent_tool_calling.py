import json

from fastapi.testclient import TestClient

try:
    from backend import agent as agent_module
    from backend import app as app_module
    from backend.app import app
    from backend.models import UserProfile
except ImportError:
    import agent as agent_module
    import app as app_module
    from app import app
    from models import UserProfile


def _response(message):
    return {"choices": [{"message": message}]}


def _tool_call(call_id, name, arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments),
        },
    }


def test_ambiguous_prompt_asks_exactly_one_question_without_cart_write(
    monkeypatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GENIE_LLM_ENABLED", "true")
    session_id = "ambiguous-agent"
    response = agent_module.handle_chat(
        session_id,
        "something nice",
        UserProfile(diet="veg", city="Bengaluru"),
    )

    assert response["status"] == "clarify"
    assert response["reply"].count("?") == 1
    assert response["cart"]["items"] == []
    assert response["tool_trace"] == []


def test_multi_turn_make_two_and_swap_update_cart(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GENIE_LLM_ENABLED", "true")
    responses = [
        _response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    _tool_call(
                        "call-1",
                        "add_to_cart",
                        {
                            "session_id": "multi-turn",
                            "dish_id": "D0001",
                            "quantity": 1,
                            "diet": "veg",
                        },
                    )
                ],
            }
        ),
        _response(
            {"role": "assistant", "content": "Added the dosa."}
        ),
        _response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    _tool_call(
                        "call-2",
                        "add_to_cart",
                        {
                            "session_id": "multi-turn",
                            "dish_id": "D0001",
                            "quantity": 2,
                            "diet": "veg",
                        },
                    )
                ],
            }
        ),
        _response(
            {"role": "assistant", "content": "Updated it to two."}
        ),
    ]
    monkeypatch.setattr(
        agent_module,
        "post_json",
        lambda *args, **kwargs: responses.pop(0),
    )

    first = agent_module.handle_chat(
        "multi-turn",
        "order vegetarian dosa",
        UserProfile(diet="veg", city="Bengaluru"),
    )
    second = agent_module.handle_chat(
        "multi-turn",
        "make it two",
        UserProfile(diet="veg", city="Bengaluru"),
    )

    assert first["cart"]["items"][0]["quantity"] == 1
    assert second["cart"]["items"][0]["quantity"] == 2
    assert second["tool_trace"][0]["tool_name"] == "add_to_cart"


def test_preview_before_place_waits_for_explicit_yes(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GENIE_LLM_ENABLED", "true")
    responses = [
        _response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    _tool_call(
                        "call-preview",
                        "preview_order",
                        {"session_id": "preview-gate"},
                    )
                ],
            }
        ),
        _response(
            {"role": "assistant", "content": "Preview ready. Confirm?"}
        ),
        _response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    _tool_call(
                        "call-place",
                        "place_order",
                        {
                            "session_id": "preview-gate",
                            "confirmation_id": "placeholder",
                        },
                    )
                ],
            }
        ),
        _response(
            {"role": "assistant", "content": "Order placed."}
        ),
    ]
    monkeypatch.setattr(
        agent_module,
        "post_json",
        lambda *args, **kwargs: responses.pop(0),
    )
    app_module._get_state_store().save_cart(
        app_module.scoped_session_id("preview-gate", "preview-gate"),
        [
            {
                "dish_id": "D0001",
                "restaurant_id": "R001",
                "name": "Mysore Masala Dosa",
                "quantity": 1,
                "unit_price": 343,
                "line_total": 343,
            }
        ],
    )
    agent_module.SESSION_STORE.carts[
        app_module.scoped_session_id("preview-gate", "preview-gate")
    ] = []

    preview = agent_module.handle_chat(
        "preview-gate",
        "preview my order",
        UserProfile(diet="veg", city="Bengaluru"),
    )
    assert preview["tool_trace"][0]["tool_name"] == "preview_order"

    placed = agent_module.handle_chat(
        "preview-gate",
        "yes",
        UserProfile(diet="veg", city="Bengaluru"),
    )
    assert placed["tool_trace"][0]["tool_name"] == "place_order"


def test_openrouter_timeout_returns_clear_retry(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GENIE_LLM_ENABLED", "true")

    def fail(*args, **kwargs):
        raise TimeoutError("mock timeout")

    monkeypatch.setattr(agent_module, "post_json", fail)
    response = agent_module.handle_chat(
        "timeout-agent",
        "order vegetarian dosa",
        UserProfile(diet="veg", city="Bengaluru"),
    )

    assert response["status"] == "retry"
    assert "retry" in response["reply"].lower()
    assert response["ai_telemetry"]["mode"] == "openrouter_error"


def test_chat_stream_emits_tool_trace_and_reply(monkeypatch) -> None:
    expected = {
        "status": "pending_confirmation",
        "reply": "Added the dosa.",
        "applied_constraints": {},
        "candidates": [],
        "blocked_items": [],
        "safe_swaps": [],
        "shielded_injections": [],
        "cart": {
            "items": [],
            "subtotal": 0,
            "requires_confirmation": True,
            "requires_double_confirmation": False,
        },
        "tool_trace": [
            {
                "tool_name": "add_to_cart",
                "args_summary": '{"dish_id": "D0001"}',
                "status": "ok",
                "result_summary": "Added",
            }
        ],
        "ai_telemetry": {"mode": "openrouter"},
    }
    monkeypatch.setattr(app_module, "chat", lambda payload, request: expected)

    response = TestClient(app).post(
        "/chat/stream",
        json={"session_id": "trace-stream", "profile": {}},
    )
    events = []
    for block in response.text.strip().split("\n\n"):
        event_name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if event_name:
            events.append((event_name, data))

    assert ("tool_trace", expected["tool_trace"][0]) in events
    assert ("reply", {"reply": "Added the dosa."}) in events
