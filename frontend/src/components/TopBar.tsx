import type { Dispatch, SetStateAction } from "react";
import type { HealthResponse, UserProfile } from "../types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = ["veg", "jain", "egg", "nonveg"];
const ALLERGENS = [
  "peanut",
  "tree_nut",
  "gluten",
  "dairy",
  "soy",
  "egg",
  "shellfish",
];

interface TopBarProps {
  profile: UserProfile;
  setProfile: Dispatch<SetStateAction<UserProfile>>;
  onNewSession: () => void;
  health: HealthResponse | null;
  healthLoading: boolean;
  healthError: string | null;
  evalOpen: boolean;
  onToggleEval: () => void;
}

export default function TopBar({
  profile,
  setProfile,
  onNewSession,
  health,
  healthLoading,
  healthError,
  evalOpen,
  onToggleEval,
}: TopBarProps) {
  const isHealthy = health?.status === "ok";
  const healthLabel = healthLoading
    ? "CHECKING API"
    : isHealthy
      ? `${health.restaurants.toLocaleString("en-IN")} venues · ${health.dishes.toLocaleString("en-IN")} dishes`
      : "API UNREACHABLE";

  function toggleAllergen(allergen: string) {
    setProfile((current) => ({
      ...current,
      allergens: current.allergens.includes(allergen)
        ? current.allergens.filter((item) => item !== allergen)
        : [...current.allergens, allergen],
    }));
  }

  return (
    <header className="top-bar">
      <a className="brand-lockup" href="/" aria-label="Twiggy Genie home">
        <span className="brand-name">Twiggy Genie</span>
        <span className="brand-caption mono">SAFE COMMERCE WORKBENCH</span>
      </a>

      <div className="profile-controls" aria-label="Order profile">
        <label className="control-group city-control">
          <span className="control-label mono">CITY</span>
          <select
            aria-label="City"
            value={profile.city}
            onChange={(event) =>
              setProfile((current) => ({ ...current, city: event.target.value }))
            }
          >
            {CITIES.map((city) => (
              <option key={city} value={city}>
                {city}
              </option>
            ))}
          </select>
        </label>

        <fieldset className="control-group diet-control">
          <legend className="control-label mono">DIET</legend>
          <div className="segmented-control">
            {DIETS.map((diet) => (
              <button
                key={diet}
                type="button"
                className={profile.diet === diet ? "is-selected" : ""}
                aria-pressed={profile.diet === diet}
                onClick={() =>
                  setProfile((current) => ({ ...current, diet }))
                }
              >
                {diet}
              </button>
            ))}
          </div>
        </fieldset>

        <fieldset className="control-group allergen-control">
          <legend className="control-label mono">AVOID</legend>
          <div className="allergen-chips">
            {ALLERGENS.map((allergen) => {
              const active = profile.allergens.includes(allergen);
              return (
                <button
                  key={allergen}
                  type="button"
                  className={`allergen-chip${active ? " is-active" : ""}`}
                  aria-pressed={active}
                  onClick={() => toggleAllergen(allergen)}
                >
                  {allergen.replace("_", " ")}
                </button>
              );
            })}
          </div>
        </fieldset>

        <label className="control-group budget-control">
          <span className="control-label mono">MAX</span>
          <span className="budget-input">
            <span aria-hidden="true">₹</span>
            <input
              aria-label="Maximum budget in rupees"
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

      <div className="top-bar-actions">
        <div
          className={`api-health${isHealthy ? " is-healthy" : healthLoading ? " is-loading" : " is-unreachable"}`}
          role="status"
          aria-live="polite"
          title={healthError ?? undefined}
        >
          <span className="health-dot" aria-hidden="true" />
          <span className="health-label mono">{healthLabel}</span>
        </div>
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
    </header>
  );
}
