import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any

try:
    from .guardrails import normalize_allergen
    from .models import Dish, UserProfile
    from .seed import DISHES_BY_ID, RESTAURANTS_BY_ID
except ImportError:
    from guardrails import normalize_allergen
    from models import Dish, UserProfile
    from seed import DISHES_BY_ID, RESTAURANTS_BY_ID


SUPPORTED_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)


CITY_THEMES: dict[str, dict[str, Any]] = {
    "Bengaluru": {
        "city": "Bengaluru",
        "accent_palette": ["#7C3AED", "#22C55E", "#F8FAFC"],
        "hero_mood": "garden-tech",
        "tagline": "Fresh finds in India's garden city",
        "ambient_gradient": ["#312E81", "#7C3AED", "#DCFCE7"],
    },
    "Mumbai": {
        "city": "Mumbai",
        "accent_palette": ["#F97316", "#0EA5E9", "#FEF3C7"],
        "hero_mood": "coastal-energy",
        "tagline": "Fast, bright bites by the bay",
        "ambient_gradient": ["#0EA5E9", "#F97316", "#FEF3C7"],
    },
    "Delhi": {
        "city": "Delhi",
        "accent_palette": ["#DC2626", "#EA580C", "#FFF7ED"],
        "hero_mood": "royal-warmth",
        "tagline": "Bold flavours from the capital",
        "ambient_gradient": ["#991B1B", "#DC2626", "#FDBA74"],
    },
    "Hyderabad": {
        "city": "Hyderabad",
        "accent_palette": ["#B45309", "#10B981", "#FEF3C7"],
        "hero_mood": "heritage-spice",
        "tagline": "Royal spice, timeless comfort",
        "ambient_gradient": ["#78350F", "#B45309", "#D1FAE5"],
    },
    "Chennai": {
        "city": "Chennai",
        "accent_palette": ["#0F766E", "#F59E0B", "#ECFEFF"],
        "hero_mood": "coastal-classic",
        "tagline": "South Indian warmth, sea-breeze fresh",
        "ambient_gradient": ["#134E4A", "#0F766E", "#FEF3C7"],
    },
    "Pune": {
        "city": "Pune",
        "accent_palette": ["#4F46E5", "#F43F5E", "#F8FAFC"],
        "hero_mood": "youthful-hills",
        "tagline": "Easygoing plates from the hills",
        "ambient_gradient": ["#312E81", "#4F46E5", "#FCE7F3"],
    },
}


def get_city_theme_spec(city: str) -> dict[str, Any]:
    for supported in SUPPORTED_CITIES:
        if city.casefold() == supported.casefold():
            return dict(CITY_THEMES[supported])
    return dict(CITY_THEMES["Bengaluru"])


def _deterministic_caption_constraints(
    caption: str,
    current_profile: UserProfile,
) -> tuple[dict[str, Any], list[str]]:
    text = caption.lower().strip()
    extracted: dict[str, Any] = {
        "diet": None,
        "allergens": [],
        "budget": None,
        "max_eta_minutes": None,
    }

    diet_match = re.search(
        r"\b(jain|vegan|vegetarian|veg|egg|eggetarian|non[- ]?veg)\b",
        text,
    )
    if diet_match:
        raw_diet = diet_match.group(1)
        if raw_diet in ("vegetarian", "vegan", "veg"):
            extracted["diet"] = "veg"
        elif raw_diet == "eggetarian":
            extracted["diet"] = "egg"
        elif raw_diet in ("nonveg", "non veg", "non-veg"):
            extracted["diet"] = "nonveg"
        else:
            extracted["diet"] = raw_diet

    allergen_aliases = {
        "tree nut": "tree_nut",
        "treenut": "tree_nut",
        "shell fish": "shellfish",
        "shellfish": "shellfish",
        "soya": "soy",
        "soy": "soy",
        "milk": "dairy",
        "dairy": "dairy",
        "peanut": "peanut",
        "peanuts": "peanut",
        "egg": "egg",
        "eggs": "egg",
        "gluten": "gluten",
    }
    allergens: list[str] = []
    for alias, _ in allergen_aliases.items():
        if re.search(rf"\b{re.escape(alias)}\b", text):
            canonical = normalize_allergen(alias)
            if canonical not in allergens:
                allergens.append(canonical)
    extracted["allergens"] = allergens

    budget_match = re.search(
        r"\b(?:under|below|max(?:imum)?|budget)\s*(?:rs\.?|rupees?|inr)?\s*(\d+)\b",
        text,
    )
    if budget_match:
        extracted["budget"] = int(budget_match.group(1))

    eta_match = re.search(
        r"\b(?:under|within)\s*(\d+)\s*(?:minutes?|mins)\b",
        text,
    )
    if eta_match:
        extracted["max_eta_minutes"] = int(eta_match.group(1))

    if not extracted["diet"] and not allergens and extracted["budget"] is None:
        return extracted, ["No dietary or allergen constraint could be determined from the caption."]
    return extracted, []


def extract_constraints_from_media(
    image_base64: str | None = None,
    mime_type: str | None = None,
    caption: str | None = None,
    current_profile: UserProfile | None = None,
) -> dict[str, Any]:
    profile = current_profile or UserProfile()
    extracted, warnings = _deterministic_caption_constraints(
        caption or "",
        profile,
    )

    api_key = os.getenv("OPENAI_API_KEY")
    if api_key:
        if not image_base64:
            warnings.append("No image was supplied; only the caption was considered.")
        else:
            try:
                payload = {
                    "model": "gpt-4o-mini",
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Extract diet, allergens, budget, and ETA constraints "
                                "from the image/caption. Never claim dish facts. "
                                "Return JSON with diet, allergens, budget, max_eta_minutes."
                            ),
                        },
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": caption or "Analyze the image for dietary constraints.",
                                },
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:{mime_type or 'image/jpeg'};base64,{image_base64}"
                                    },
                                },
                            ],
                        },
                    ],
                    "temperature": 0,
                }
                request = urllib.request.Request(
                    "https://api.openai.com/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=4) as response:
                    data = json.loads(response.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("vision response was not an object")

                extracted_allergens: list[str] = []
                for value in parsed.get("allergens", []):
                    if isinstance(value, str):
                        canonical = normalize_allergen(value)
                        if canonical not in extracted_allergens:
                            extracted_allergens.append(canonical)
                extracted = {
                    "diet": parsed.get("diet"),
                    "allergens": extracted_allergens,
                    "budget": parsed.get("budget"),
                    "max_eta_minutes": parsed.get("max_eta_minutes"),
                }
                return {
                    "mode": "vision",
                    "extracted_constraints": extracted,
                    "profile_delta": {
                        "diet": extracted["diet"],
                        "allergens": extracted["allergens"],
                        "budget": extracted["budget"],
                    },
                    "requires_user_confirmation": True,
                    "warnings": warnings,
                    "current_profile": profile.model_dump(),
                }
            except Exception as exc:
                warnings.append(f"Vision extraction failed: {type(exc).__name__}")

    if not api_key:
        warnings.append("OPENAI_API_KEY is unset; used deterministic caption parsing.")
    return {
        "mode": "deterministic_fallback",
        "extracted_constraints": extracted,
        "profile_delta": {
            "diet": extracted["diet"],
            "allergens": extracted["allergens"],
            "budget": extracted["budget"],
        },
        "requires_user_confirmation": True,
        "warnings": warnings,
        "current_profile": profile.model_dump(),
    }


def resolve_dish_media(
    dish_id: str,
    cuisine: str | None = None,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
) -> dict[str, Any]:
    dish = DISHES_BY_ID.get(dish_id)
    if dish is not None:
        cuisine = cuisine or (
            RESTAURANTS_BY_ID[dish.restaurant_id].cuisine
            if dish.restaurant_id in RESTAURANTS_BY_ID
            else "Indian"
        )
        veg_type = dish.veg_type
        jain_friendly = dish.jain_friendly

    lowered_cuisine = (cuisine or "Indian").lower()
    if "south" in lowered_cuisine or "dosa" in lowered_cuisine:
        archetype = "south_indian_plate"
        accent = "#F59E0B"
    elif "pizza" in lowered_cuisine or "italian" in lowered_cuisine:
        archetype = "pizza_plate"
        accent = "#EF4444"
    elif "dessert" in lowered_cuisine or "sweet" in lowered_cuisine:
        archetype = "dessert_plate"
        accent = "#EC4899"
    elif veg_type == "veg":
        archetype = "vegetarian_bowl"
        accent = "#22C55E"
    elif veg_type == "egg":
        archetype = "egg_dish"
        accent = "#FACC15"
    else:
        archetype = "savory_plate"
        accent = "#F97316"

    label = dish.name if dish is not None else dish_id
    escaped_label = (
        label.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' width='640' height='360' "
        f"viewBox='0 0 640 360'><rect width='640' height='360' rx='24' "
        f"fill='{accent}'/><circle cx='320' cy='180' r='118' fill='#FFF7ED'/>"
        "<circle cx='320' cy='180' r='92' fill='#FB923C'/>"
        f"<text x='320' y='328' text-anchor='middle' fill='#FFFFFF' "
        f"font-family='sans-serif' font-size='24'>{escaped_label}</text></svg>"
    )
    data_uri = "data:image/svg+xml;utf8," + urllib.parse.quote(svg)
    return {
        "dish_id": dish_id,
        "archetype": archetype,
        "placeholder_type": "svg",
        "image_uri": data_uri,
        "alt_text": f"Illustrative placeholder for {label}",
        "jain_friendly": bool(jain_friendly),
        "veg_type": veg_type,
        "cuisine": cuisine,
    }
