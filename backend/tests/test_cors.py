from fastapi.testclient import TestClient

try:
    from backend.app import app
    from backend import app as app_module
except ImportError:
    from app import app
    import app as app_module


def test_cors_is_outermost_middleware() -> None:
    assert app.user_middleware[0].cls is app_module.CORSMiddleware


def test_preflight_allows_deployed_frontend_origin() -> None:
    response = TestClient(app).options(
        "/cart/add",
        headers={
            "Origin": "https://twiggy-genie-devray11.vercel.app",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-user-token",
        },
    )

    assert response.status_code in (200, 204)
    assert (
        response.headers["access-control-allow-origin"]
        == "https://twiggy-genie-devray11.vercel.app"
    )
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "POST" in response.headers["access-control-allow-methods"]
    allowed_headers = {
        header.strip()
        for header in response.headers["access-control-allow-headers"].lower().split(",")
    }
    assert {"content-type", "x-user-token"} <= allowed_headers


def test_preflight_allows_local_vite_origins() -> None:
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        response = TestClient(app).options(
            "/cart/add",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-user-token",
            },
        )

        assert response.status_code in (200, 204)
        assert response.headers["access-control-allow-origin"] == origin
