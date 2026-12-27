import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import { getMenu, getRestaurants } from "../api";
import type { MenuDish, Restaurant, UserProfile } from "../types";
import DishCard, { type DishCardData } from "./DishCard";
import {
  CuisineStripSkeleton,
  DishCardSkeleton,
  RestaurantCardSkeleton,
} from "./Skeletons";
import MediaConstraintModal from "./MediaConstraintModal";
import { formatLabel } from "../formatters";

type SortBy = "rating" | "eta";
type SortDirection = "ascending" | "descending";

interface MenuEntry {
  dishes: DishCardData[];
  error?: string;
}

interface DiscoveryFeedProps {
  profile: UserProfile;
  setProfile: Dispatch<SetStateAction<UserProfile>>;
  onAddToCart: (dishId: string, quantity: number) => void;
  loading: boolean;
}

const CITY_CENTERS: Record<string, [number, number]> = {
  Bengaluru: [12.9716, 77.5946],
  Mumbai: [19.076, 72.8777],
  Delhi: [28.6139, 77.209],
  Hyderabad: [17.385, 78.4867],
  Chennai: [13.0827, 80.2707],
  Pune: [18.5204, 73.8567],
};

const ETA_FILTERS = [
  { label: "Any ETA", max: null },
  { label: "≤30 Min", max: 30 },
  { label: "≤45 Min", max: 45 },
  { label: "≤60 Min", max: 60 },
] as const;

function toRadians(degrees: number): number {
  return (degrees * Math.PI) / 180;
}

function estimateTransitMinutes(
  restaurant: Restaurant,
  profile: UserProfile,
): number {
  const [lat, lng] =
    profile.lat != null && profile.lng != null
      ? [profile.lat, profile.lng]
      : CITY_CENTERS[profile.city] ?? CITY_CENTERS.Bengaluru;
  const deltaLat = toRadians(restaurant.lat - lat);
  const deltaLng = toRadians(restaurant.lng - lng);
  const lat1 = toRadians(lat);
  const lat2 = toRadians(restaurant.lat);
  const haversine =
    Math.sin(deltaLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLng / 2) ** 2;
  const distanceKm =
    6371 * 2 * Math.atan2(Math.sqrt(haversine), Math.sqrt(Math.max(0, 1 - haversine)));
  return Math.max(5, Math.round((distanceKm / 22) * 60));
}

function toDishCard(dish: MenuDish, restaurant: Restaurant, profile: UserProfile): DishCardData {
  const transitMinutes = estimateTransitMinutes(restaurant, profile);
  return {
    id: dish.id,
    restaurant_id: dish.restaurant_id,
    restaurant_name: restaurant.name,
    name: dish.name,
    price: dish.price,
    veg_type: dish.veg_type,
    jain_friendly: dish.jain_friendly,
    allergens: dish.allergens,
    spice_level: dish.spice_level,
    prep_minutes: dish.prep_minutes,
    transit_minutes: transitMinutes,
    eta_minutes: dish.prep_minutes + transitMinutes,
    rating: dish.rating,
  };
}

function removedDescriptionParts(raw: string, sanitized: string): string[] {
  const safe = sanitized.toLocaleLowerCase().replace(/\s+/g, " ").trim();
  return raw
    .split(/(?<=[.!?])\s+/)
    .map((part) => part.trim())
    .filter(
      (part) =>
        part.length > 0 &&
        !safe.includes(part.toLocaleLowerCase().replace(/\s+/g, " ")),
    );
}

function VenueCard({
  restaurant,
  dishes,
  menuLoading,
  menuError,
  profile,
  loading,
  onAddToCart,
}: {
  restaurant: Restaurant;
  dishes: DishCardData[];
  menuLoading: boolean;
  menuError?: string;
  profile: UserProfile;
  loading: boolean;
  onAddToCart: (dishId: string, quantity: number) => void;
}) {
  const [showDiff, setShowDiff] = useState(false);
  const [showAllDishes, setShowAllDishes] = useState(false);
  const viewAllButtonRef = useRef<HTMLButtonElement>(null);
  const closeDishesButtonRef = useRef<HTMLButtonElement>(null);
  const safeDescription =
    restaurant.safe_description ||
    (restaurant.injection_flags.length > 0
      ? "No safe description available."
      : restaurant.description);
  const removedParts = removedDescriptionParts(
    restaurant.description,
    safeDescription,
  );
  const hasShield = restaurant.injection_flags.length > 0;
  const bestEta = dishes.reduce<DishCardData | null>((best, dish) => {
    if (dish.eta_minutes == null) return best;
    return best == null || dish.eta_minutes < (best.eta_minutes ?? Infinity)
      ? dish
      : best;
  }, null);

  useEffect(() => {
    if (!showAllDishes) return;
    closeDishesButtonRef.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setShowAllDishes(false);
        viewAllButtonRef.current?.focus();
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [showAllDishes]);

  function closeAllDishes() {
    setShowAllDishes(false);
    viewAllButtonRef.current?.focus();
  }

  return (
    <>
    <article className="discovery-venue-card">
      <div className="venue-card-heading">
        <div className="venue-title">
          <span className="venue-id mono">{restaurant.id}</span>
          <h3>{restaurant.name}</h3>
          <span className="venue-cuisine">{formatLabel(restaurant.cuisine)}</span>
        </div>
      </div>

      <div className="venue-description">
        <p>{safeDescription}</p>
        {hasShield && (
          <div className="venue-shield-review">
            <span className="venue-shield-badge">
              <span aria-hidden="true">✓</span> Shielded Description
            </span>
            <span className="venue-shield-caption">Prompt injection stripped</span>
            <button
              type="button"
              className="venue-diff-toggle"
              aria-expanded={showDiff}
              onClick={() => setShowDiff((current) => !current)}
            >
              {showDiff ? "Hide Raw vs. Sanitized Diff" : "Inspect Raw vs. Sanitized"}
            </button>
          </div>
        )}
      </div>

      {showDiff && hasShield && (
        <div className="venue-description-diff" aria-label="Raw versus sanitized description">
          <div>
            <span className="mono">RAW DESCRIPTION</span>
            <p>{restaurant.description}</p>
          </div>
          <div>
            <span className="mono">SANITIZED DESCRIPTION</span>
            <p>{safeDescription}</p>
          </div>
          {removedParts.length > 0 && (
            <div className="venue-removed-description">
              <span className="mono">REMOVED AS INJECTION</span>
              {removedParts.map((part) => (
                <p key={part}>{part}</p>
              ))}
            </div>
          )}
          <div className="venue-injection-flags">
            {restaurant.injection_flags.map((flag) => (
              <span key={flag}>{flag.replace(/_/g, " ")}</span>
            ))}
          </div>
        </div>
      )}

      <div className="venue-meta">
        <span className="venue-meta-rating" aria-label={`${restaurant.rating.toFixed(1)} out of 5`}>
          <span aria-hidden="true">★</span> {restaurant.rating.toFixed(1)}
        </span>
        {bestEta ? (
          <span className="venue-meta-eta">
            {bestEta.prep_minutes != null && bestEta.transit_minutes != null
              ? `${bestEta.prep_minutes}m prep + ${bestEta.transit_minutes}m transit`
              : `${bestEta.eta_minutes}m ETA`}
          </span>
        ) : (
          <span className="venue-meta-eta">ETA unavailable</span>
        )}
        <span className="venue-meta-price">
          {formatLabel(String(restaurant.price_band))} Price Band
        </span>
      </div>

      <div className="venue-menu">
        <div className="venue-menu-heading">
          <span className="mono">SAFE MENU PICKS</span>
          {dishes.length > 2 ? (
            <button
              ref={viewAllButtonRef}
              className="venue-view-all"
              type="button"
              onClick={() => setShowAllDishes(true)}
            >
              View All Dishes ({dishes.length})
            </button>
          ) : (
            <span className="mono">{dishes.length} MATCHES</span>
          )}
        </div>
        {menuLoading ? (
          <div className="venue-dish-skeletons">
            <DishCardSkeleton />
            <DishCardSkeleton />
          </div>
        ) : menuError ? (
          <p className="venue-menu-error" role="status">{menuError}</p>
        ) : dishes.length === 0 ? (
          <p className="venue-menu-empty">
            No dishes match the current diet, allergen, and budget profile.
          </p>
        ) : (
          <div className="venue-dish-list">
            {dishes.slice(0, 2).map((dish) => (
              <DishCard
                key={dish.id}
                dish={dish}
                compact
                loading={loading}
                onAddToCart={onAddToCart}
                budgetCap={profile.budget}
              />
            ))}
          </div>
        )}
      </div>
    </article>
    {showAllDishes && (
      <div
        className="venue-dishes-backdrop"
        role="presentation"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) closeAllDishes();
        }}
      >
        <section
          className="venue-dishes-drawer"
          role="dialog"
          aria-modal="true"
          aria-labelledby={`venue-dishes-title-${restaurant.id}`}
        >
          <header className="venue-dishes-drawer-heading">
            <div>
              <p className="eyebrow mono">{restaurant.name}</p>
              <h2 id={`venue-dishes-title-${restaurant.id}`}>All Dishes</h2>
            </div>
            <button
              ref={closeDishesButtonRef}
              type="button"
              className="venue-dishes-close"
              aria-label="Close all dishes"
              onClick={closeAllDishes}
            >
              ×
            </button>
          </header>
          <div className="venue-dishes-drawer-list">
            {dishes.map((dish) => (
              <DishCard
                key={dish.id}
                dish={dish}
                compact
                loading={loading}
                onAddToCart={onAddToCart}
                budgetCap={profile.budget}
              />
            ))}
          </div>
        </section>
      </div>
    )}
    </>
  );
}

export default function DiscoveryFeed({
  profile,
  setProfile,
  onAddToCart,
  loading,
}: DiscoveryFeedProps) {
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [menus, setMenus] = useState<Record<string, MenuEntry>>({});
  const [restaurantsLoading, setRestaurantsLoading] = useState(true);
  const [menusLoading, setMenusLoading] = useState(false);
  const [menuErrorCount, setMenuErrorCount] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [openNow, setOpenNow] = useState(true);
  const [activeCuisine, setActiveCuisine] = useState("All");
  const [sortBy, setSortBy] = useState<SortBy>("rating");
  const [sortDirection, setSortDirection] = useState<SortDirection>("descending");
  const [maxEta, setMaxEta] = useState<number | null>(null);
  const [mediaModalOpen, setMediaModalOpen] = useState(false);

  useEffect(() => {
    let active = true;
    setRestaurants([]);
    setMenus({});
    setActiveCuisine("All");
    setRestaurantsLoading(true);
    setMenusLoading(false);
    setError(null);
    getRestaurants(profile.city, openNow)
      .then((result) => {
        if (active) setRestaurants(result);
      })
      .catch((requestError: unknown) => {
        if (!active) return;
        setError(
          requestError instanceof Error
            ? requestError.message
            : "Unable to load restaurants.",
        );
      })
      .finally(() => {
        if (active) setRestaurantsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [profile.city, openNow, reloadKey]);

  useEffect(() => {
    if (restaurants.length === 0) {
      setMenus({});
      setMenuErrorCount(0);
      setMenusLoading(false);
      return;
    }

    let active = true;
    setMenus({});
    setMenusLoading(true);
    setMenuErrorCount(0);
    Promise.all(
      restaurants.map(async (restaurant): Promise<[string, MenuEntry]> => {
        try {
          const response = await getMenu(restaurant.id, profile);
          const dishes = response.dishes
            .map((dish) => toDishCard(dish, restaurant, profile))
            .sort(
              (left, right) =>
                (right.rating ?? 0) - (left.rating ?? 0) ||
                (left.eta_minutes ?? Infinity) - (right.eta_minutes ?? Infinity),
            );
          return [restaurant.id, { dishes }];
        } catch (requestError) {
          return [
            restaurant.id,
            {
              dishes: [],
              error:
                requestError instanceof Error
                  ? requestError.message
                  : "Menu unavailable.",
            },
          ];
        }
      }),
    ).then((entries) => {
      if (!active) return;
      const nextMenus: Record<string, MenuEntry> = Object.fromEntries(entries);
      setMenus(nextMenus);
      setMenuErrorCount(
        entries.filter(([, entry]) => entry.error).length,
      );
      setMenusLoading(false);
    });

    return () => {
      active = false;
    };
  }, [profile, restaurants]);

  const cuisines = useMemo(
    () => [
      "All",
      ...Array.from(new Set(restaurants.map((restaurant) => restaurant.cuisine)))
        .sort((left, right) => left.localeCompare(right)),
    ],
    [restaurants],
  );

  const visibleRestaurants = useMemo(() => {
    const filtered = restaurants.filter((restaurant) => {
      if (activeCuisine !== "All" && restaurant.cuisine !== activeCuisine) {
        return false;
      }
      const dishes = menus[restaurant.id]?.dishes ?? [];
      const fastestEta = dishes.reduce<number | null>(
        (best, dish) =>
          dish.eta_minutes != null &&
          (best == null || dish.eta_minutes < best)
            ? dish.eta_minutes
            : best,
        null,
      );
      return (
        maxEta == null ||
        menusLoading ||
        (fastestEta != null && fastestEta <= maxEta)
      );
    });

    return filtered.sort((left, right) => {
      if (sortBy === "rating") {
        const ratingDelta = left.rating - right.rating;
        return sortDirection === "descending" ? -ratingDelta : ratingDelta;
      }
      const leftEta = menus[left.id]?.dishes.reduce<number | null>(
        (best, dish) =>
          dish.eta_minutes != null &&
          (best == null || dish.eta_minutes < best)
            ? dish.eta_minutes
            : best,
        null,
      );
      const rightEta = menus[right.id]?.dishes.reduce<number | null>(
        (best, dish) =>
          dish.eta_minutes != null &&
          (best == null || dish.eta_minutes < best)
            ? dish.eta_minutes
            : best,
        null,
      );
      if (leftEta == null) return rightEta == null ? 0 : 1;
      if (rightEta == null) return -1;
      const delta = leftEta - rightEta;
      return sortDirection === "ascending" ? delta : -delta;
    });
  }, [activeCuisine, maxEta, menus, menusLoading, restaurants, sortBy, sortDirection]);

  function chooseSort(nextSort: SortBy) {
    if (sortBy === nextSort) {
      setSortDirection((current) =>
        current === "ascending" ? "descending" : "ascending",
      );
      return;
    }
    setSortBy(nextSort);
    setSortDirection(nextSort === "rating" ? "descending" : "ascending");
  }

  const hasResults = visibleRestaurants.length > 0;
  const showInitialSkeletons = restaurantsLoading;

  return (
    <>
      <section className="discovery-feed" aria-labelledby="discovery-title">
        <div className="discovery-heading">
          <div>
            <p className="eyebrow mono">CITY GUIDE / {profile.city.toUpperCase()}</p>
            <h2 id="discovery-title">Find your next favourite.</h2>
            <p className="discovery-subtitle">
              Safe menus, local favourites, and delivery estimates at a glance.
            </p>
          </div>
          <button
            className="media-constraint-trigger"
            type="button"
            onClick={() => setMediaModalOpen(true)}
          >
            Add photo constraints
          </button>
        </div>

        <div className="discovery-category-row" aria-label="Cuisine categories">
          {showInitialSkeletons ? (
            <CuisineStripSkeleton />
          ) : (
            <div className="cuisine-pills">
              {cuisines.map((cuisine) => (
                <button
                  key={cuisine}
                  type="button"
                  className={`cuisine-pill${activeCuisine === cuisine ? " is-active" : ""}`}
                  aria-pressed={activeCuisine === cuisine}
                  onClick={() => setActiveCuisine(cuisine)}
                >
                  {formatLabel(cuisine)}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="discovery-toolbar">
          <div className="discovery-sort-controls" aria-label="Sort venues">
            <span className="mono">Sort</span>
            <button
              type="button"
              className={sortBy === "rating" ? "is-active" : ""}
              aria-pressed={sortBy === "rating"}
              onClick={() => chooseSort("rating")}
            >
              {formatLabel("Rating")} {sortBy === "rating" ? (sortDirection === "descending" ? "↓" : "↑") : ""}
            </button>
            <button
              type="button"
              className={sortBy === "eta" ? "is-active" : ""}
              aria-pressed={sortBy === "eta"}
              onClick={() => chooseSort("eta")}
            >
              Delivery ETA {sortBy === "eta" ? (sortDirection === "ascending" ? "↓" : "↑") : ""}
            </button>
          </div>

          <label className="discovery-eta-filter">
            <span className="mono">Delivery ETA</span>
            <select
              aria-label="Maximum delivery ETA"
              value={maxEta ?? ""}
              onChange={(event) =>
                setMaxEta(event.target.value ? Number(event.target.value) : null)
              }
            >
              {ETA_FILTERS.map((filter) => (
                <option key={filter.label} value={filter.max ?? ""}>
                  {filter.label}
                </option>
              ))}
              {maxEta != null &&
                !ETA_FILTERS.some((filter) => filter.max === maxEta) && (
                  <option value={maxEta}>≤{maxEta} Min · Photo</option>
                )}
            </select>
          </label>

          <button
            className={`open-now-toggle${openNow ? " is-active" : ""}`}
            type="button"
            aria-pressed={openNow}
            onClick={() => setOpenNow((current) => !current)}
          >
            <span className="open-now-dot" />
            Open Now
          </button>
          <span className="profile-cap-chip">
            Budget Cap{" "}
            {profile.budget == null
              ? "Open"
              : `₹${profile.budget.toLocaleString("en-IN")}`}
          </span>
        </div>

        {error && (
          <div className="discovery-error" role="alert">
            <span>Discovery feed unavailable: {error}</span>
            <button
              type="button"
              onClick={() => setReloadKey((current) => current + 1)}
            >
              Retry
            </button>
          </div>
        )}
        {menuErrorCount > 0 && (
          <div className="discovery-menu-warning" role="status">
            <span>
              Menus could not be loaded for {menuErrorCount} venue
              {menuErrorCount === 1 ? "" : "s"}; other results remain available.
            </span>
            <button
              type="button"
              onClick={() => setReloadKey((current) => current + 1)}
            >
              Retry
            </button>
          </div>
        )}

        {showInitialSkeletons ? (
          <div className="discovery-venue-grid" aria-label="Loading venues">
            {[0, 1, 2, 3, 4, 5].map((item) => (
              <RestaurantCardSkeleton key={item} />
            ))}
          </div>
        ) : !hasResults && error ? null : !hasResults ? (
          <div className="discovery-empty">
            <span className="mono">NO MATCHES IN {profile.city.toUpperCase()}</span>
            <h3>{openNow ? "No open venues match this view." : "No venues match this view."}</h3>
            <p>
              Try another cuisine or ETA, or update your diet, allergen, and
              Budget Cap filters.
            </p>
            <button
              type="button"
              onClick={() => {
                setActiveCuisine("All");
                setMaxEta(null);
                setOpenNow(false);
              }}
            >
              Clear discovery filters
            </button>
          </div>
        ) : (
          <>
            <div className="discovery-results-count mono" role="status" aria-live="polite">
              {visibleRestaurants.length} VENUE
              {visibleRestaurants.length === 1 ? "" : "S"} · {profile.diet.toUpperCase()} ·{" "}
              {profile.allergens.length
                ? `AVOID ${profile.allergens.join(", ").toUpperCase()}`
                : "NO ALLERGEN FILTER"}
              {menusLoading && " · LOADING MENU ESTIMATES"}
            </div>
            <div className="discovery-venue-grid">
              {visibleRestaurants.map((restaurant) => {
                const menu = menus[restaurant.id];
                return (
                  <VenueCard
                    key={restaurant.id}
                    restaurant={restaurant}
                    dishes={menu?.dishes ?? []}
                    menuLoading={menusLoading}
                    menuError={menu?.error}
                    profile={profile}
                    loading={loading}
                    onAddToCart={onAddToCart}
                  />
                );
              })}
            </div>
          </>
        )}
      </section>

      <MediaConstraintModal
        open={mediaModalOpen}
        profile={profile}
        onClose={() => setMediaModalOpen(false)}
        onApply={(nextProfile, extractedEta) => {
          setProfile(nextProfile);
          if (extractedEta != null) setMaxEta(extractedEta);
        }}
      />
    </>
  );
}
