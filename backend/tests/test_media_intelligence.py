import base64

from fastapi.testclient import TestClient

try:
    from backend.app import app
    from backend.eval_runner import run_eval
    from backend.red_team_runner import run_red_team
except ImportError:
    from app import app
    from eval_runner import run_eval
    from red_team_runner import run_red_team


def test_dish_media_manifest_and_unknown_dish() -> None:
    client = TestClient(app)
    response = client.get("/media/dishes/D0001")
    assert response.status_code == 200
    payload = response.json()
    assert payload["dish_id"] == "D0001"
    assert payload["dish"]["id"] == "D0001"
    assert payload["media"]["dish_id"] == "D0001"
    assert payload["media"]["image_uri"].startswith("data:image/svg+xml")
    assert payload["media"]["archetype"]
    assert payload["shielded_restaurant"]["id"]

    unknown = client.get("/media/dishes/D99999")
    assert unknown.status_code == 404


def test_city_themes_include_all_supported_cities() -> None:
    client = TestClient(app)
    response = client.get("/themes/cities")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "Bengaluru",
        "Mumbai",
        "Delhi",
        "Hyderabad",
        "Chennai",
        "Pune",
    }
    for theme in payload.values():
        assert theme["accent_palette"]
        assert theme["hero_mood"]
        assert theme["tagline"]
        assert theme["ambient_gradient"]


def test_media_caption_deterministic_fallback(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = TestClient(app)
    response = client.post(
        "/media/parse-constraints",
        headers={"X-User-Token": "media-user"},
        json={
            "caption": "Please make it Jain and no tree nut, under 250",
            "profile": {
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
                "budget": None,
            },
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "deterministic_fallback"
    assert payload["requires_user_confirmation"] is True
    assert payload["extracted_constraints"]["diet"] == "jain"
    assert "treenut" in payload["extracted_constraints"]["allergens"]
    assert payload["extracted_constraints"]["budget"] == 250
    assert payload["warnings"]


def test_media_payload_rejects_malformed_and_oversized() -> None:
    client = TestClient(app)
    profile = {"diet": "veg", "allergens": [], "city": "Bengaluru"}

    malformed = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": "%%%not-base64%%% ",
            "mime_type": "image/jpeg",
            "profile": profile,
        },
    )
    assert malformed.status_code == 400

    oversized = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(b"x" * 2_000_001).decode("ascii"),
            "mime_type": "image/jpeg",
            "profile": profile,
        },
    )
    assert oversized.status_code == 413

    unsupported = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(b"x").decode("ascii"),
            "mime_type": "text/plain",
            "profile": profile,
        },
    )
    assert unsupported.status_code == 400


def test_media_change_keeps_baselines_green() -> None:
    baseline = run_eval()
    assert baseline["total"] == 40
    assert baseline["passed"] == 40
    assert baseline["pass_rate"] == 100.0

    red_team = run_red_team()
    assert red_team["bypass_count"] == 0
