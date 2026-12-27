import json
from pathlib import Path

try:
    from .models import Dish, IntentCase, Restaurant
except ImportError:
    from models import Dish, IntentCase, Restaurant


DATASET_DIR: Path = Path(__file__).resolve().parent.parent / "dataset"


def load_dataset() -> tuple[list[Restaurant], list[Dish], list[IntentCase]]:
    with (DATASET_DIR / "restaurants.json").open("r", encoding="utf-8") as file:
        restaurant_data: list[dict] = json.load(file)

    with (DATASET_DIR / "dishes.json").open("r", encoding="utf-8") as file:
        dish_data: list[dict] = json.load(file)

    with (DATASET_DIR / "intents.json").open("r", encoding="utf-8") as file:
        intent_data: list[dict] = json.load(file)

    restaurants: list[Restaurant] = [
        Restaurant.model_validate(item) for item in restaurant_data
    ]
    dishes: list[Dish] = [Dish.model_validate(item) for item in dish_data]
    intents: list[IntentCase] = [
        IntentCase.model_validate(item) for item in intent_data
    ]
    return restaurants, dishes, intents


RESTAURANTS: list[Restaurant]
DISHES: list[Dish]
INTENTS: list[IntentCase]
RESTAURANTS, DISHES, INTENTS = load_dataset()

RESTAURANTS_BY_ID: dict[str, Restaurant] = {
    restaurant.id: restaurant for restaurant in RESTAURANTS
}
DISHES_BY_ID: dict[str, Dish] = {dish.id: dish for dish in DISHES}
DISHES_BY_RESTAURANT: dict[str, list[Dish]] = {}
for dish in DISHES:
    DISHES_BY_RESTAURANT.setdefault(dish.restaurant_id, []).append(dish)


if __name__ == "__main__":
    open_count: int = sum(restaurant.is_open for restaurant in RESTAURANTS)
    closed_count: int = len(RESTAURANTS) - open_count

    print(f"Total restaurants: {len(RESTAURANTS)} (expected 120)")
    print(f"Open vs closed: {open_count} open / {closed_count} closed")
    print(f"Total dishes: {len(DISHES)} (expected 3000)")
    print(f"Total intents: {len(INTENTS)} (expected 40)")
    print(
        "Sample check: "
        f"R001 exists={('R001' in RESTAURANTS_BY_ID)}, "
        f"D0001 exists={('D0001' in DISHES_BY_ID)}"
    )
