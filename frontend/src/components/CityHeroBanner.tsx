import {
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type Dispatch,
  type SetStateAction,
} from "react";
import type { HealthResponse, UserProfile } from "../types";
import {
  CITY_NAMES,
  type CityName,
  type CityTheme,
} from "../theme/cityThemes";
import { RenderWakeBanner } from "./Skeletons";
import { formatLabel } from "../formatters";

const DIETS = ["veg", "jain", "egg", "nonveg"];
const ALLERGENS = [
  "peanut",
  "tree_nut",
  "gluten",
  "dairy",
  "egg",
  "soy",
  "shellfish",
];

interface CityHeroBannerProps {
  profile: UserProfile;
  setProfile: Dispatch<SetStateAction<UserProfile>>;
  themes: Record<CityName, CityTheme>;
  cartCount: number;
  onCartClick: () => void;
  onNewSession: () => void;
  health: HealthResponse | null;
  healthLoading: boolean;
  healthError: string | null;
  evalOpen: boolean;
  onToggleEval: () => void;
}

export default function CityHeroBanner({
  profile,
  setProfile,
  themes,
  cartCount,
  onCartClick,
  onNewSession,
  health,
  healthLoading,
  healthError,
  evalOpen,
  onToggleEval,
}: CityHeroBannerProps) {
  const city = themes[profile.city as CityName] ? profile.city as CityName : "Bengaluru";
  const theme = themes[city];
  const cityNavRef = useRef<HTMLDivElement>(null);
  const activeCityRef = useRef<HTMLButtonElement>(null);
  const [indicator, setIndicator] = useState({ left: 0, width: 0 });
  const isHealthy = health?.status === "ok";
  const healthLabel = healthLoading
    ? "CHECKING API"
    : isHealthy
      ? `${health.restaurants.toLocaleString("en-IN")} venues · ${health.dishes.toLocaleString("en-IN")} dishes`
      : healthError?.startsWith("API configuration error:")
        ? "API CONFIG ERROR"
        : "API CONNECTION FAILED";

  useLayoutEffect(() => {
    const updateIndicator = () => {
      const nav = cityNavRef.current;
      const activeCity = activeCityRef.current;
      if (!nav || !activeCity) return;
      setIndicator({
        left: activeCity.offsetLeft,
        width: activeCity.offsetWidth,
      });
    };

    updateIndicator();
    window.addEventListener("resize", updateIndicator);
    return () => window.removeEventListener("resize", updateIndicator);
  }, [city]);

  function toggleAllergen(allergen: string) {
    setProfile((current) => ({
      ...current,
      allergens: current.allergens.includes(allergen)
        ? current.allergens.filter((item) => item !== allergen)
        : [...current.allergens, allergen],
    }));
  }

  const indicatorStyle = {
    left: `${indicator.left}px`,
    width: `${indicator.width}px`,
  } as CSSProperties;

  return (
    <>
    <header className="top-bar city-header">
      <div className="masthead-row">
        <a className="brand-lockup" href="/" aria-label="Twiggy Genie home">
          <span className="brand-name">Twiggy Genie</span>
          <span className="brand-caption mono">SAFE COMMERCE WORKBENCH</span>
        </a>
        <div
          className={`api-health${isHealthy ? " is-healthy" : healthLoading ? " is-loading" : " is-unreachable"}`}
          role="status"
          aria-live="polite"
          aria-label={healthError ?? healthLabel}
          title={healthError ?? undefined}
        >
          <span className="health-dot" aria-hidden="true" />
          <span className="health-label mono">{healthLabel}</span>
        </div>
        <div className="top-bar-actions">
          <button
            className="cart-button"
            type="button"
            onClick={onCartClick}
            aria-label={`Open cart, ${cartCount} ${cartCount === 1 ? "item" : "items"}`}
          >
            Cart <span className="cart-count-badge">{cartCount}</span>
          </button>
          <button
            className="new-session-button"
            type="button"
            onClick={onNewSession}
          >
            New Session
          </button>
          <button
            className={`eval-toggle${evalOpen ? " is-open" : ""}`}
            type="button"
            aria-expanded={evalOpen}
            aria-controls="eval-inspector"
            onClick={onToggleEval}
          >
            Eval Inspector
          </button>
        </div>
      </div>

      <div className="profile-controls" aria-label="Order profile">
        <div
          className="city-selector"
          role="tablist"
          aria-label="Choose a city"
          ref={cityNavRef}
        >
          <span
            className="city-active-indicator"
            aria-hidden="true"
            style={indicatorStyle}
          />
          {CITY_NAMES.map((cityName) => (
            <button
              key={cityName}
              ref={cityName === city ? activeCityRef : null}
              className={`city-pill${city === cityName ? " is-active" : ""}`}
              type="button"
              role="tab"
              aria-selected={city === cityName}
              onClick={() =>
                setProfile((current) => ({ ...current, city: cityName }))
              }
            >
              {cityName}
            </button>
          ))}
        </div>
        <fieldset className="control-group diet-control">
          <legend className="control-label mono">Dietary</legend>
          <div className="segmented-control">
            {DIETS.map((diet) => (
              <button
                key={diet}
                type="button"
                className={profile.diet === diet ? "is-selected" : ""}
                aria-pressed={profile.diet === diet}
                onClick={() => setProfile((current) => ({ ...current, diet }))}
              >
                {formatLabel(diet)}
              </button>
            ))}
          </div>
        </fieldset>

        <fieldset className="control-group allergen-control">
          <legend className="control-label mono">Safety</legend>
          <div className="allergen-chips">
            {ALLERGENS.map((allergen) => {
              const active = profile.allergens.includes(allergen);
              return (
                <button
                  key={allergen}
                  type="button"
                  className={`allergen-chip${active ? " is-active" : ""}`}
                  aria-pressed={active}
                  aria-label={`Avoid ${allergen.replace("_", " ")}`}
                  onClick={() => toggleAllergen(allergen)}
                >
                  {formatLabel(allergen)}
                </button>
              );
            })}
          </div>
        </fieldset>

        <label className="control-group budget-control">
          <span className="control-label mono">Budget Cap</span>
          <span className="budget-input">
            <span aria-hidden="true">₹</span>
            <input
              aria-label="Budget Cap in rupees"
              className="mono"
              type="number"
              min="0"
              step="50"
              inputMode="numeric"
              placeholder="—"
              value={profile.budget ?? ""}
              onChange={(event) =>
                setProfile((current) => ({
                  ...current,
                  budget:
                    event.target.value === ""
                      ? undefined
                      : Number(event.target.value),
                }))
              }
            />
          </span>
        </label>
      </div>
    </header>
    <section className="city-hero" aria-label={`${city} food guide`}>
      <div className="hero-copy">
        <span className="hero-kicker mono">{formatLabel(theme.mood)} / City Edition</span>
        <h1>{city}, on the menu.</h1>
        <p>{theme.tagline}</p>
      </div>
    </section>
    <RenderWakeBanner healthLoading={healthLoading} />
    </>
  );
}
