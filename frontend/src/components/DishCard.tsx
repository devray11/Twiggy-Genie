import { useEffect, useMemo, useRef, useState } from "react";
import { getDishMedia } from "../api";
import { formatLabel } from "../formatters";

export interface DishCardData {
  id: string;
  restaurant_id: string;
  restaurant_name?: string;
  name: string;
  price: number;
  veg_type?: string;
  jain_friendly?: boolean;
  allergens: string[];
  spice_level?: number;
  prep_minutes?: number;
  transit_minutes?: number;
  eta_minutes?: number;
  rating?: number;
  why_fits?: string;
}

export interface SafeSwapOption {
  id: string;
  name: string;
  price: number;
}

interface DishCardProps {
  dish: DishCardData;
  onAddToCart: (dishId: string, quantity: number) => void;
  loading?: boolean;
  compact?: boolean;
  directAdd?: boolean;
  safeSwap?: boolean;
  blockedReasons?: string[];
  safeSwaps?: SafeSwapOption[];
  onSwap?: (dishId: string) => void;
  budgetCap?: number | null;
  parsedLimit?: number | null;
}

const PLACEHOLDER_ACCENTS = ["#7C3AED", "#0F766E", "#EA580C", "#4F46E5"];

function escapeXml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function createFallbackImage(dish: DishCardData): string {
  const hash = Array.from(dish.id).reduce(
    (result, character) => result + character.charCodeAt(0),
    0,
  );
  const accent = PLACEHOLDER_ACCENTS[hash % PLACEHOLDER_ACCENTS.length];
  const label = escapeXml(dish.name);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480"><rect width="640" height="480" fill="${accent}"/><circle cx="320" cy="210" r="132" fill="#FFF7ED"/><ellipse cx="320" cy="210" rx="100" ry="78" fill="#FDBA74"/><text x="320" y="405" text-anchor="middle" fill="#FFFFFF" font-family="sans-serif" font-size="26">${label}</text></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export function SafeSwapPill({
  swap,
  onSwap,
}: {
  swap: SafeSwapOption;
  onSwap: (dishId: string) => void;
}) {
  return (
    <button
      className="safe-swap-pill"
      type="button"
      onClick={() => onSwap(swap.id)}
      title={`Add safe swap ${swap.name} for ₹${swap.price.toLocaleString("en-IN")}`}
    >
      <span>Safe swap</span>
      <strong>{swap.name}</strong>
      <span className="mono">₹{swap.price.toLocaleString("en-IN")}</span>
    </button>
  );
}

export default function DishCard({
  dish,
  onAddToCart,
  loading = false,
  compact = false,
  directAdd = false,
  safeSwap = false,
  blockedReasons = [],
  safeSwaps = [],
  onSwap,
  budgetCap,
  parsedLimit,
}: DishCardProps) {
  const imageRef = useRef<HTMLDivElement>(null);
  const fallbackImage = useMemo(
    () => createFallbackImage(dish),
    [dish.id, dish.name],
  );
  const [imageSource, setImageSource] = useState(fallbackImage);
  const [imageAlt, setImageAlt] = useState(`Illustration of ${dish.name}`);
  const [mediaDiet, setMediaDiet] = useState(dish.veg_type ?? "");
  const [pendingQuantity, setPendingQuantity] = useState<number | null>(null);
  const isBlocked = blockedReasons.length > 0;
  const dietLabel = mediaDiet || "DISH";

  useEffect(() => {
    let active = true;
    setImageSource(fallbackImage);
    setImageAlt(`Illustration of ${dish.name}`);
    setMediaDiet(dish.veg_type ?? "");

    const fetchMedia = async () => {
      try {
        const response = await getDishMedia(dish.id);
        const imageUri = response.media.image_uri.replace(
          /^data:image\/svg\+xml;utf8,/i,
          "data:image/svg+xml;charset=utf-8,",
        );
        if (
          active &&
          typeof imageUri === "string" &&
          imageUri.startsWith("data:image/")
        ) {
          setImageSource(imageUri);
          setImageAlt(response.media.alt_text);
          setMediaDiet(response.dish.veg_type);
        }
      } catch {
        // The deterministic illustration remains visible when optional media is unavailable.
      }
    };

    const imageNode = imageRef.current;
    if (!imageNode || typeof IntersectionObserver === "undefined") {
      void fetchMedia();
      return () => {
        active = false;
      };
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          observer.disconnect();
          void fetchMedia();
        }
      },
      { rootMargin: "160px" },
    );
    observer.observe(imageNode);
    return () => {
      active = false;
      observer.disconnect();
    };
  }, [dish.id, dish.name, fallbackImage]);

  return (
    <article
      className={`dish-card${compact ? " dish-card--compact" : ""}${safeSwap ? " dish-card--safe-swap" : ""}${isBlocked ? " dish-card--blocked" : ""}`}
    >
      <div className="dish-card-image" ref={imageRef}>
        <img
          src={imageSource}
          alt={imageAlt}
          loading="lazy"
          onError={() => setImageSource(fallbackImage)}
        />
      </div>
      <div className="dish-card-content">
        <div className="dish-card-heading">
          <div>
            <h3>{dish.name}</h3>
            <p className="dish-card-restaurant mono">
              {dish.restaurant_name ?? dish.restaurant_id}
              {dish.restaurant_name && ` · ${dish.restaurant_id}`}
              {dish.rating != null && ` · ★ ${dish.rating.toFixed(1)}`}
            </p>
          </div>
          <strong className="dish-card-price mono">
            ₹{dish.price.toLocaleString("en-IN")}
          </strong>
        </div>

        <details className="dish-tag-details">
          <summary aria-label={`Dietary, allergen, and delivery details for ${dish.name}`}>
            Diet &amp; Details
          </summary>
          <div className="dish-tag-popover">
            {mediaDiet && <span className={`dish-tag diet-${dietLabel}`}>{formatLabel(dietLabel)}</span>}
            {dish.jain_friendly && <span className="dish-tag">{formatLabel("Jain")}</span>}
            {dish.spice_level != null && (
              <span className="dish-tag">{formatLabel(`Spice ${dish.spice_level}`)}</span>
            )}
            {dish.prep_minutes != null && dish.transit_minutes != null && (
              <span className="dish-tag">
                {dish.prep_minutes} Min Prep + {dish.transit_minutes} Min Transit
              </span>
            )}
            {dish.eta_minutes != null &&
              (dish.prep_minutes == null || dish.transit_minutes == null) && (
                <span className="dish-tag">{dish.eta_minutes} Min ETA</span>
              )}
            {dish.allergens.map((allergen) => (
              <span key={allergen} className="dish-tag dish-tag--allergen">
                Contains {formatLabel(allergen)}
              </span>
            ))}
            {budgetCap != null && (
              <span className="dish-tag">
                Budget Cap ₹{budgetCap.toLocaleString("en-IN")}
              </span>
            )}
            {parsedLimit != null && (
              <span className="dish-tag">
                Parsed Limit ₹{parsedLimit.toLocaleString("en-IN")}
              </span>
            )}
          </div>
        </details>

        {dish.why_fits && <p className="dish-why-fits">{dish.why_fits}</p>}

        {blockedReasons.length > 0 && (
          <div className="dish-blocked-reasons" role="note">
            <strong>Not eligible</strong>
            {blockedReasons.map((reason) => (
              <span key={reason}>{reason.replace(/_/g, " ")}</span>
            ))}
          </div>
        )}

        {safeSwaps.length > 0 && onSwap && (
          <div className="dish-safe-swaps">
            {safeSwaps.map((swap) => (
              <SafeSwapPill key={swap.id} swap={swap} onSwap={onSwap} />
            ))}
          </div>
        )}

        {!isBlocked && (
          directAdd ? (
            <button
              className="dish-add-button"
              type="button"
              disabled={loading}
              onClick={() => onAddToCart(dish.id, 1)}
            >
              Add
            </button>
          ) : pendingQuantity == null ? (
            <button
              className="dish-add-button"
              type="button"
              disabled={loading}
              onClick={() => setPendingQuantity(1)}
            >
              Add
            </button>
          ) : (
            <div className="dish-add-selection">
              <div className="dish-quantity-stepper" aria-label={`Quantity for ${dish.name}`}>
                <button
                  type="button"
                  aria-label="Decrease quantity"
                  disabled={loading || pendingQuantity <= 1}
                  onClick={() =>
                    setPendingQuantity((quantity) =>
                      quantity == null ? 1 : Math.max(1, quantity - 1),
                    )
                  }
                >
                  −
                </button>
                <output aria-live="polite">{pendingQuantity}</output>
                <button
                  type="button"
                  aria-label="Increase quantity"
                  disabled={loading}
                  onClick={() =>
                    setPendingQuantity((quantity) => (quantity ?? 0) + 1)
                  }
                >
                  +
                </button>
              </div>
              <button
                className="dish-add-confirm"
                type="button"
                disabled={loading}
                onClick={() => {
                  onAddToCart(dish.id, pendingQuantity);
                  setPendingQuantity(null);
                }}
              >
                {safeSwap ? "Add Safe Swap" : `Add ${pendingQuantity}`}
              </button>
              <button
                className="dish-add-cancel"
                type="button"
                disabled={loading}
                onClick={() => setPendingQuantity(null)}
              >
                Cancel
              </button>
            </div>
          )
        )}
      </div>
    </article>
  );
}
