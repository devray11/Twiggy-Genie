from fastapi.testclient import TestClient

try:
    from backend.ai_concierge import build_tradeoff_summary
    from backend.app import app
    from backend.eval_runner import run_eval
    from backend.red_team_runner import run_red_team
except ImportError:
    from ai_concierge import build_tradeoff_summary
    from app import app
    from eval_runner import run_eval
    from red_team_runner import run_red_team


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
