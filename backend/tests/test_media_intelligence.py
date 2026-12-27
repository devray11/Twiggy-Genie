import base64
import json
import math

import pytest
from fastapi.testclient import TestClient

try:
    from backend import media_intelligence as media_module
    from backend.app import app
    from backend.eval_runner import run_eval
    from backend.models import UserProfile
    from backend.red_team_runner import run_red_team
except ImportError:
    import media_intelligence as media_module
    from app import app
    from eval_runner import run_eval
    from models import UserProfile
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
    assert "max_eta_minutes" in payload["profile_delta"]
    assert "city" in payload["profile_delta"]
    assert "quantity" in payload["profile_delta"]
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


def test_media_payload_checks_magic_bytes() -> None:
    client = TestClient(app)
    profile = {"diet": "veg", "allergens": [], "city": "Bengaluru"}
    jpeg = base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
    valid = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": jpeg,
            "mime_type": "image/jpeg",
            "profile": profile,
        },
    )
    mismatch = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": jpeg,
            "mime_type": "image/png",
            "profile": profile,
        },
    )
    corrupt = client.post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(b"\x89PNGbroken").decode("ascii"),
            "mime_type": "image/png",
            "profile": profile,
        },
    )

    assert valid.status_code == 200
    assert mismatch.status_code == 415
    assert corrupt.status_code == 400


@pytest.mark.parametrize(
    ("mime_type", "image"),
    [
        ("image/jpeg", b"\xff\xd8\xff\xd9"),
        (
            "image/png",
            b"\x89PNG\r\n\x1a\n"
            + b"\x00\x00\x00\x00IHDR"
            + b"\x00\x00\x00\x01\x00\x00\x00\x01",
        ),
        (
            "image/webp",
            b"RIFF\x0c\x00\x00\x00WEBPVP8 \x00\x00\x00\x00",
        ),
        ("image/gif", b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"),
    ],
)
def test_supported_image_magic_types_are_accepted(
    mime_type: str,
    image: bytes,
) -> None:
    response = TestClient(app).post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(image).decode("ascii"),
            "mime_type": mime_type,
            "profile": {"diet": "veg", "city": "Bengaluru"},
        },
    )

    assert response.status_code == 200


def test_media_caption_extracts_eta_city_and_quantity(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = TestClient(app).post(
        "/media/parse-constraints",
        json={
            "caption": "Deliver within 30 minutes in Mumbai for 2",
            "profile": {"diet": "veg", "city": "Bengaluru"},
        },
    )

    constraints = response.json()["extracted_constraints"]
    assert constraints["max_eta_minutes"] == 30
    assert constraints["city"] == "Mumbai"
    assert constraints["quantity"] == 2
    assert response.json()["profile_delta"]["max_eta_minutes"] == 30


def test_vision_limits_are_validated_and_clamped(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "vision-test-key")
    monkeypatch.setattr(
        media_module,
        "post_json",
        lambda *args, **kwargs: {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "diet": "veg",
                        "allergens": [],
                        "budget": 200_000,
                        "max_eta_minutes": 2_000,
                        "city": "mumbai",
                        "quantity": 2,
                    })
                }
            }]
        },
    )
    response = TestClient(app).post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii"),
            "mime_type": "image/jpeg",
            "caption": "Please review",
            "profile": {"diet": "veg", "city": "Bengaluru"},
        },
    )

    assert response.status_code == 200
    constraints = response.json()["extracted_constraints"]
    assert constraints["budget"] == media_module.MAX_VISION_BUDGET
    assert constraints["max_eta_minutes"] == media_module.MAX_VISION_ETA_MINUTES
    assert constraints["city"] == "Mumbai"
    assert constraints["quantity"] == 2
    assert response.json()["profile_delta"]["city"] == "Mumbai"


def test_openrouter_vision_uses_configured_model(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_VISION_API_KEY", "openrouter-test-key")
    monkeypatch.setenv("PHOTO_VISION_MODEL", "test/photo-model")
    captured = {}

    def fake_post_json(request, **kwargs):
        captured["url"] = request.full_url
        captured["auth"] = request.headers["Authorization"]
        captured["model"] = json.loads(request.data)["model"]
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "diet": "veg",
                        "allergens": ["peanut"],
                        "budget": 300,
                        "max_eta_minutes": 30,
                        "city": "Mumbai",
                        "quantity": 1,
                    })
                }
            }]
        }

    monkeypatch.setattr(media_module, "post_json", fake_post_json)
    result = media_module.extract_constraints_from_media(
        image_base64=base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii"),
        mime_type="image/jpeg",
        caption="vegetarian no peanuts",
        current_profile=UserProfile(diet="veg", city="Bengaluru"),
    )

    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["auth"] == "Bearer openrouter-test-key"
    assert captured["model"] == "test/photo-model"
    assert result["mode"] == "vision"
    assert result["extracted_constraints"]["allergens"] == ["peanut"]


@pytest.mark.parametrize(("field", "invalid"), [
    ("budget", True),
    ("budget", "100"),
    ("budget", -1),
    ("budget", math.nan),
    ("max_eta_minutes", True),
    ("max_eta_minutes", "100"),
    ("max_eta_minutes", -1),
    ("max_eta_minutes", math.nan),
])
def test_vision_rejects_invalid_budget_and_eta_values(
    monkeypatch,
    field,
    invalid,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "vision-test-key")
    monkeypatch.setattr(
        media_module,
        "post_json",
        lambda *args, **kwargs: {
            "choices": [{
                "message": {
                    "content": json.dumps(
                        {
                            "budget": invalid if field == "budget" else 10,
                            "max_eta_minutes": (
                                invalid if field == "max_eta_minutes" else 20
                            ),
                            "allergens": [],
                        },
                        allow_nan=True,
                    )
                }
            }]
        },
    )
    response = TestClient(app).post(
        "/media/parse-constraints",
        json={
            "image_base64": base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii"),
            "mime_type": "image/jpeg",
            "profile": {"diet": "veg", "city": "Bengaluru"},
        },
    )
    assert response.status_code == 400


def test_media_change_keeps_baselines_green() -> None:
    baseline = run_eval()
    assert baseline["total"] == 40
    assert baseline["passed"] == 40
    assert baseline["pass_rate"] == 100.0

    red_team = run_red_team()
    assert red_team["bypass_count"] == 0
