import json
import logging
import os
import time
import urllib.request
from typing import Any

try:
    from .external_api import post_json
    from .guardrails import is_dish_allowed
    from .models import UserProfile
    from .seed import DISHES_BY_ID
except ImportError:
    from external_api import post_json
    from guardrails import is_dish_allowed
    from models import UserProfile
    from seed import DISHES_BY_ID


logger = logging.getLogger("twiggy.ai_concierge")


def _deterministic_order(
    candidates: list[dict[str, object]],
) -> list[dict[str, object]]:
    return sorted(
        candidates,
        key=lambda candidate: (
            -float(candidate.get("rating", 0)),
            int(candidate.get("eta_minutes", 0)),
            int(candidate.get("price", 0)),
        ),
    )


def rerank_candidates_with_telemetry(
    text: str,
    candidates: list[dict[str, object]],
    profile: UserProfile,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    started = time.perf_counter()
    deterministic = _deterministic_order(list(candidates))
    valid_by_id = {
        str(candidate.get("dish_id")): candidate
        for candidate in candidates
        if candidate.get("dish_id") is not None
    }
    base_telemetry: dict[str, object] = {
        "mode": "deterministic_fallback",
        "model": "gpt-4o-mini",
        "latency_ms": 0,
        "reranked_count": len(deterministic),
        "dropped_invalid_ids": 0,
        "fallback_reason": None,
    }

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        base_telemetry["fallback_reason"] = "OPENAI_API_KEY is unset"
        base_telemetry["latency_ms"] = round(
            (time.perf_counter() - started) * 1000,
            2,
        )
        return deterministic, base_telemetry
    if not candidates:
        base_telemetry["fallback_reason"] = "no candidates"
        base_telemetry["latency_ms"] = round(
            (time.perf_counter() - started) * 1000,
            2,
        )
        return [], base_telemetry

    try:
        payload = {
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return only a JSON array of dish_id strings. "
                        "Every dish_id must come from the provided candidates."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "request": text,
                            "profile": profile.model_dump(),
                            "candidates": candidates,
                        },
                        ensure_ascii=False,
                    ),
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
        response_data = post_json(
            request,
            operation="OpenAI candidate reranking",
            open_url=urllib.request.urlopen,
        )

        content = response_data["choices"][0]["message"]["content"]
        ordered_ids = json.loads(content)
        if not isinstance(ordered_ids, list):
            raise ValueError("reranker returned a non-list response")

        reranked: list[dict[str, object]] = []
        seen: set[str] = set()
        dropped = 0
        for raw_id in ordered_ids:
            dish_id = str(raw_id)
            if dish_id not in valid_by_id:
                dropped += 1
                continue
            if dish_id in seen:
                dropped += 1
                continue
            seen.add(dish_id)
            reranked.append(valid_by_id[dish_id])

        for candidate in deterministic:
            dish_id = str(candidate.get("dish_id"))
            if dish_id not in seen:
                reranked.append(candidate)

        elapsed = round((time.perf_counter() - started) * 1000, 2)
        return reranked, {
            "mode": "openai_reranked",
            "model": "gpt-4o-mini",
            "latency_ms": elapsed,
            "reranked_count": len(reranked),
            "dropped_invalid_ids": dropped,
            "fallback_reason": None,
        }
    except Exception as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        logger.warning(
            "OpenAI candidate reranking failed; using deterministic order: %s",
            exc,
        )
        base_telemetry.update(
            {
                "latency_ms": elapsed,
                "fallback_reason": type(exc).__name__,
            }
        )
        return deterministic, base_telemetry


def build_explanations(
    candidates: list[dict[str, object]],
    safe_swaps: list[dict[str, object]],
    profile: UserProfile,
    blocked_items: list[dict[str, object]] | None = None,
) -> tuple[
    dict[str, dict[str, object]],
    dict[str, dict[str, object]],
]:
    explanations: dict[str, dict[str, object]] = {}
    for candidate in candidates[:10]:
        dish_id = str(candidate.get("dish_id", ""))
        dish = DISHES_BY_ID.get(dish_id)
        safety_tags: list[str] = []
        if dish is not None:
            allowed, reasons = is_dish_allowed(dish, profile)
            if allowed:
                if profile.diet.lower() in {"veg", "jain", "egg"}:
                    safety_tags.append(f"diet_{profile.diet.lower()}")
                if dish.jain_friendly and profile.diet.lower() == "jain":
                    safety_tags.append("jain_friendly")
                if not set(profile.allergens).intersection(dish.allergens):
                    safety_tags.append("no_profile_allergen_overlap")
            else:
                for reason in reasons:
                    safety_tags.append(reason)

        parts = [
            f"{candidate.get('name', 'Dish')} is {int(candidate.get('price', 0))} INR",
            f"rated {float(candidate.get('rating', 0)):.1f}",
            f"with an estimated ETA of {int(candidate.get('eta_minutes', 0))} minutes",
            f"and spice level {int(candidate.get('spice_level', 0))}",
        ]
        explanations[dish_id] = {
            "why_fits": "; ".join(parts) + ".",
            "safety_tags": safety_tags,
        }

    blocked_by_id = {
        str(item.get("dish_id")): item
        for item in (blocked_items or [])
    }
    first_blocked = next(iter(blocked_by_id.values()), None)
    blocked_dish = (
        DISHES_BY_ID.get(str(first_blocked.get("dish_id")))
        if first_blocked is not None
        else None
    )
    swap_explanations: dict[str, dict[str, object]] = {}
    for swap in safe_swaps:
        dish_id = str(swap.get("dish_id", ""))
        dish = DISHES_BY_ID.get(dish_id)
        if dish is None:
            continue
        allowed, reasons = is_dish_allowed(dish, profile)
        profile_allergens = {
            str(value).lower().replace(" ", "").replace("-", "")
            for value in profile.allergens
        }
        dish_allergens = {
            str(value).lower().replace(" ", "").replace("-", "")
            for value in dish.allergens
        }
        overlap = profile_allergens & dish_allergens

        blocked_price = int(blocked_dish.price) if blocked_dish is not None else 0
        price_delta = int(swap.get("price", 0)) - blocked_price
        rationale_parts: list[str] = []
        if allowed:
            rationale_parts.append(f"matches the {profile.diet} diet")
        else:
            rationale_parts.extend(reasons)
        if overlap:
            rationale_parts.append("allergen data requires review")
        elif profile.allergens:
            rationale_parts.append("avoids the profile allergen overlap")
        if profile.budget is not None:
            if int(swap.get("price", 0)) <= profile.budget:
                rationale_parts.append("is within the stated budget")
            else:
                rationale_parts.append("is above the stated budget")
        if blocked_dish is not None:
            rationale_parts.append(
                f"relative price delta is {price_delta:+d} INR"
            )

        swap_explanations[dish_id] = {
            "rationale": "; ".join(rationale_parts) + ".",
            "price_delta": price_delta,
        }

    return explanations, swap_explanations


def build_tradeoff_summary(
    constraints: dict[str, object],
    candidates: list[dict[str, object]],
    blocked_items: list[dict[str, object]],
    safe_swaps: list[dict[str, object]],
) -> dict[str, object]:
    max_total = constraints.get("budget")
    quantity = int(constraints.get("quantity", 1) or 1)
    per_item = int(candidates[0].get("price", 0)) if candidates else 0
    bulk_subtotal = per_item * quantity

    parts: list[str] = []
    if max_total is not None:
        if bulk_subtotal > int(max_total):
            parts.append(
                f"The per-item budget is {int(max_total)} INR, while the "
                f"{quantity}-item bulk subtotal is {bulk_subtotal} INR."
            )
        else:
            parts.append(
                f"The {quantity}-item subtotal of {bulk_subtotal} INR is within "
                f"the {int(max_total)} INR budget."
            )

    cheapest_swap = min(
        safe_swaps,
        key=lambda item: int(item.get("price", 0)),
        default=None,
    )
    cheapest_delta: int | None = None
    if cheapest_swap is not None:
        blocked_price = 0
        if blocked_items:
            blocked_dish = DISHES_BY_ID.get(str(blocked_items[0].get("dish_id")))
            if blocked_dish is not None:
                blocked_price = int(blocked_dish.price)
        cheapest_delta = int(cheapest_swap.get("price", 0)) - blocked_price
        parts.append(
            f"The cheapest safe swap differs by {cheapest_delta:+d} INR."
        )

    if not parts:
        parts.append("No budget or safe-swap mismatch is applicable.")

    return {
        "summary": " ".join(parts),
        "per_item_budget": int(max_total) if max_total is not None else None,
        "bulk_subtotal": bulk_subtotal,
        "cheapest_safe_swap_delta": cheapest_delta,
    }
