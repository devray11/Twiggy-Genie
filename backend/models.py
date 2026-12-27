from pydantic import BaseModel, Field


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    injection_flags: list[str] = Field(default_factory=list)
    safe_description: str = ""


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list)
    price: int
    prep_minutes: int
    rating: float
    description: str = ""
    injection_flags: list[str] = Field(default_factory=list)


class UserProfile(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = None
    max_eta_minutes: int | None = None
    spice_min: int | None = None
    lat: float | None = None
    lng: float | None = None


class IntentCase(BaseModel):
    id: int
    profile: dict
    text: str
    expect: dict


class CartItem(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    quantity: int = 1
    unit_price: int
    line_total: int
