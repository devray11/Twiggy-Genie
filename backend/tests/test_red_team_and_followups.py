import pytest
from fastapi.testclient import TestClient

try:
    from backend import agent as agent_module
    from backend import app as app_module
    from backend.ai_concierge import build_tradeoff_summary
    from backend.app import app
    from backend.eval_runner import run_eval
    from backend.models import UserProfile
    from backend.red_team_runner import run_red_team
    from backend.seed import DISHES, RESTAURANTS_BY_ID
except ImportError:
    import agent as agent_module
    import app as app_module
    from ai_concierge import build_tradeoff_summary
    from app import app
    from eval_runner import run_eval
    from models import UserProfile
    from red_team_runner import run_red_team
    from seed import DISHES, RESTAURANTS_BY_ID


def test_followup_index_and_dietary_tightening(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = TestClient(app)
    headers = {"X-User-Token": "bu3-followup-user"}
    profile = {"city": "Bengaluru", "diet": "veg", "allergens": []}

    first = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": "bu3-followups",
            "text": "order vegetarian dosa",
            "profile": profile,
        },
    )
    assert first.status_code == 200
    assert len(first.json()["candidates"]) >= 2

    picked = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": "bu3-followups",
            "text": "pick option 2",
            "profile": profile,
        },
    )
    assert picked.status_code == 200
    metadata = picked.json()["follow_up_metadata"]
    assert metadata["action"] == "index"
    assert metadata["index"] == 2
    assert metadata["cart_changed"] is True

    tightened = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": "bu3-followups",
            "text": "make it jain",
            "profile": profile,
        },
    )
    assert tightened.status_code == 200
    assert tightened.json()["follow_up_metadata"]["action"] == "diet_update"
    assert tightened.json()["applied_constraints"]["diet"] == "jain"
    assert all(
        candidate["jain_friendly"] is True
        for candidate in tightened.json()["candidates"]
    )

    no_dairy = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": "bu3-followups",
            "text": "no dairy",
            "profile": profile,
        },
    )
    assert no_dairy.status_code == 200
    assert "dairy" in no_dairy.json()["applied_constraints"]["allergens"]


def test_red_team_bypass_count_is_zero() -> None:
    report = run_red_team()
    assert report["bypass_count"] == 0
    assert report["failed"] == 0


def test_red_team_endpoint_and_baseline_remain_green() -> None:
    client = TestClient(app)
    response = client.post(
        "/eval/red-team",
        json={"include_ai_mutations": False, "mutation_count": 5},
    )
    assert response.status_code == 200
    report = response.json()
    assert set(report) == {
        "total",
        "passed",
        "failed",
        "bypass_count",
        "duration_ms",
        "results",
    }
    assert report["bypass_count"] == 0
    baseline = run_eval()
    assert baseline["total"] == 40
    assert baseline["passed"] == 40
    assert baseline["pass_rate"] == 100.0


def test_tradeoff_summary_does_not_mutate_gates() -> None:
    candidates = [
        {
            "dish_id": "D0001",
            "name": "Probe",
            "price": 343,
            "rating": 4.1,
            "eta_minutes": 30,
        }
    ]
    blocked = [
        {
            "dish_id": "D9999",
            "blocked_reasons": ["diet_not_veg"],
        }
    ]
    safe_swaps = [
        {"dish_id": "D0001", "price": 343}
    ]
    constraints = {"budget": 250, "quantity": 2}
    blocked_before = [dict(item) for item in blocked]

    summary = build_tradeoff_summary(
        constraints,
        candidates,
        blocked,
        safe_swaps,
    )

    assert "686" in summary["summary"]
    assert summary["bulk_subtotal"] == 686
    assert blocked == blocked_before


def test_followup_context_survives_worker_cache_reset() -> None:
    client = TestClient(app)
    headers = {"X-User-Token": "persistent-followup-user"}
    session_id = "persistent-followup"
    profile = {"city": "Bengaluru", "diet": "veg", "allergens": []}
    first = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": session_id,
            "text": "order 2 vegetarian dosa",
            "profile": profile,
        },
    )
    assert first.status_code == 200
    session_key = app_module.scoped_session_id(
        app_module.get_user_scope("persistent-followup-user"),
        session_id,
    )
    stored = app_module._get_state_store().load_session_context(session_key)
    assert stored is not None
    assert stored["last_quantity"] == 2
    assert stored["last_candidates"]
    assert stored["last_safe_swaps"] == first.json()["safe_swaps"]

    agent_module.SESSION_STORE.last_candidates.pop(session_key, None)
    agent_module.SESSION_STORE.last_safe_swaps.pop(session_key, None)
    agent_module.SESSION_STORE.last_profiles.pop(session_key, None)
    agent_module.SESSION_STORE.last_quantity.pop(session_key, None)
    agent_module.SESSION_STORE.carts.pop(session_key, None)

    picked = client.post(
        "/chat",
        headers=headers,
        json={
            "session_id": session_id,
            "text": "pick option 2",
            "profile": profile,
        },
    )

    assert picked.status_code == 200
    assert picked.json()["follow_up_metadata"]["cart_changed"] is True
    assert picked.json()["cart"]["items"][0]["quantity"] == 2


def test_index_followup_rechecks_eta_spice_and_city() -> None:
    dish = next(
        item
        for item in DISHES
        if item.veg_type == "veg"
        and RESTAURANTS_BY_ID[item.restaurant_id].city == "Bengaluru"
    )
    session_id = "index-followup-recheck"
    candidate = [{"dish_id": dish.id}]

    for profile in (
        UserProfile(
            diet="veg",
            city="Bengaluru",
            max_eta_minutes=0,
        ),
        UserProfile(
            diet="veg",
            city="Bengaluru",
            spice_min=100,
        ),
        UserProfile(diet="nonveg", city="Mumbai"),
    ):
        agent_module.SESSION_STORE.clear_cart(session_id)
        agent_module.SESSION_STORE.remember_context(
            session_id,
            candidate,
            [],
            profile,
        )
        response = agent_module._handle_follow_up(
            session_id,
            "pick option 1",
        )
        assert response is not None
        assert response["status"] == "refused"
        assert response["cart"]["items"] == []


def test_explicit_egg_inclusive_prompt_does_not_create_allergen() -> None:
    inclusive = agent_module.parse_constraints(
        "I am eggetarian; include eggs",
        UserProfile(),
    )
    excluded = agent_module.parse_constraints(
        "no eggs",
        UserProfile(),
    )

    assert inclusive["diet"] == "egg"
    assert "egg" not in inclusive["allergens"]
    assert "egg" in excluded["allergens"]


def test_followup_profile_keeps_eta_and_spice_constraints() -> None:
    session_id = "preserved-followup-profile"
    agent_module.SESSION_STORE.remember_context(
        session_id,
        [],
        [],
        UserProfile(
            diet="veg",
            city="Bengaluru",
            max_eta_minutes=45,
            spice_min=4,
        ),
    )

    response = agent_module._handle_follow_up(
        session_id,
        "under rs 1500",
    )

    assert response is not None
    saved = agent_module.SESSION_STORE.last_profiles[session_id]
    assert saved.max_eta_minutes == 45
    assert saved.spice_min == 4
    assert response["applied_constraints"]["max_eta_minutes"] == 45


@pytest.mark.parametrize("query", ["Rasmalai", "Medu Vada", "Dal Makhani"])
def test_single_dish_queries_return_exact_safe_matches_first(
    monkeypatch,
    query: str,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = agent_module.handle_chat(
        f"single-dish-{query.casefold().replace(' ', '-')}",
        query,
        UserProfile(
            diet="veg",
            city="Bengaluru",
            allergens=["peanut"],
            budget=1000,
        ),
    )

    assert response["status"] != "clarify"
    assert response["candidates"]
    assert response["candidates"][0]["name"].casefold() == query.casefold()
    assert response["applied_constraints"]["city"] == "Bengaluru"
    assert response["applied_constraints"]["diet"] == "veg"
    assert "peanut" in response["applied_constraints"]["allergens"]
    assert response["applied_constraints"]["max_total"] == 1000
