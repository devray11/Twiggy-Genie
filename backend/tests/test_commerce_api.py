from fastapi.testclient import TestClient

try:
    from backend import app as app_module
    from backend.app import app
    from backend.guardrails import calculate_delivery_eta
    from backend.seed import DISHES_BY_ID, RESTAURANTS_BY_ID
except ImportError:
    import app as app_module
    from app import app
    from guardrails import calculate_delivery_eta
    from seed import DISHES_BY_ID, RESTAURANTS_BY_ID


def test_combined_restaurant_and_dish_filters() -> None:
    client = TestClient(app)
    response = client.get(
        "/restaurants",
        params={
            "city": "Bengaluru",
            "cuisine": "South Indian",
            "diet": "veg",
            "max_price": 500,
            "min_rating": 4,
            "max_eta": 60,
            "exclude_allergens": "peanut",
        },
    )

    assert response.status_code == 200
    assert response.json()
    for restaurant in response.json():
        assert restaurant["city"] == "Bengaluru"
        assert restaurant["cuisine"] == "South Indian"
        assert restaurant["rating"] >= 4
        assert restaurant["eta_minutes"] <= 60
        menu = client.get(
            f"/menu/{restaurant['id']}",
            params={
                "diet": "veg",
                "max_price": 500,
                "min_rating": 4,
                "max_eta": 60,
                "exclude_allergens": "peanut",
            },
        )
        assert menu.status_code == 200
        assert menu.json()["dishes"]
        for dish in menu.json()["dishes"]:
            assert dish["veg_type"] == "veg"
            assert dish["price"] <= 500
            assert dish["rating"] >= 4
            assert dish["eta_minutes"] <= 60
            assert "peanut" not in dish["allergens"]


def test_eta_formula_and_api_response_match() -> None:
    assert calculate_delivery_eta(20, 22) == 80
    assert calculate_delivery_eta(20, 0) == 25

    client = TestClient(app)
    menu = client.get("/menu/R001")
    dish = next(
        item for item in menu.json()["dishes"] if item["id"] == "D0001"
    )
    expected = app_module.estimate_eta_minutes(
        DISHES_BY_ID["D0001"],
        RESTAURANTS_BY_ID["R001"],
        city="Bengaluru",
    )

    assert dish["eta_minutes"] == expected


def test_closed_restaurant_rejected_at_add_and_place() -> None:
    client = TestClient(app)
    headers = {"X-User-Token": "closed-restaurant-user"}

    added = client.post(
        "/cart/add",
        headers=headers,
        json={
            "session_id": "closed-add",
            "dish_id": "D0301",
            "quantity": 1,
        },
    )
    assert added.status_code == 409
    assert added.json()["detail"] == {
        "error": "restaurant_closed",
        "message": "Spice Junction 13 is closed",
    }

    owner_key = app_module.get_user_scope("closed-restaurant-user")
    cart_key = app_module.scoped_session_id(owner_key, "closed-place")
    app_module.STATE_STORE.save_cart(
        cart_key,
        [
            {
                "dish_id": "D0301",
                "restaurant_id": "R013",
                "name": "Closed dish",
                "quantity": 1,
                "unit_price": 136,
                "line_total": 136,
            }
        ],
    )
    placed = client.post(
        "/cart/confirm",
        headers=headers,
        json={"session_id": "closed-place", "confirmed": True},
    )
    assert placed.status_code == 409
    assert placed.json()["detail"]["error"] == "restaurant_closed"
    assert client.get("/orders", headers=headers).json() == []


def test_full_lifecycle_and_valid_cancellation() -> None:
    client = TestClient(app)
    headers = {"X-User-Token": "lifecycle-user"}

    def place_order(session_id: str) -> str:
        client.post(
            "/cart/add",
            headers=headers,
            json={
                "session_id": session_id,
                "dish_id": "D0001",
                "quantity": 1,
            },
        )
        placed = client.post(
            "/cart/confirm",
            headers=headers,
            json={"session_id": session_id, "confirmed": True},
        )
        assert placed.status_code == 200
        return placed.json()["order_id"]

    order_id = place_order("full-lifecycle")
    expected = [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    for index, lifecycle_status in enumerate(expected):
        status = client.get(
            f"/orders/{order_id}/status",
            headers=headers,
        )
        assert status.status_code == 200
        assert status.json()["lifecycle_status"] == lifecycle_status
        assert [
            item["status"] for item in status.json()["status_history"]
        ] == expected[: index + 1]
        if index < len(expected) - 1:
            advance = client.post(
                f"/orders/{order_id}/advance",
                headers=headers,
            )
            assert advance.status_code == 200

    assert client.post(
        f"/orders/{order_id}/advance",
        headers=headers,
    ).status_code == 409

    cancellable_id = place_order("cancellable")
    assert client.post(
        f"/orders/{cancellable_id}/advance",
        headers=headers,
    ).status_code == 200
    cancelled = client.post(
        f"/orders/{cancellable_id}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert [
        item["status"] for item in cancelled.json()["status_history"]
    ] == ["PLACED", "ACCEPTED", "CANCELLED"]

    assert client.post(
        f"/orders/{cancellable_id}/cancel",
        headers=headers,
    ).status_code == 409
