import { useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import { getMenu, getRestaurants, userToken } from "../api";
import DishCard, {
  SafeSwapPill,
  type DishCardData,
} from "./DishCard";
import { DishCardSkeleton } from "./Skeletons";
import type {
  ChatResponse,
  DishCandidate,
  MenuDish,
  Restaurant,
  UserProfile,
} from "../types";

export interface WorkbenchTurn {
  role: "user" | "assistant";
  text?: string;
  response?: ChatResponse;
}

interface WorkbenchProps {
  profile: UserProfile;
  sessionId: string;
  messages: WorkbenchTurn[];
  loading: boolean;
  lastApiLatencyMs: number | null;
  onSendMessage: (text: string) => void;
  onAddToCart: (dishId: string, quantity: number) => void;
  onNewSession: () => void;
  showResults?: boolean;
  requestInFlight?: boolean;
  onCancelMessage?: () => void;
  workspaceTitle?: string;
  workspaceEyebrow?: string;
}

const QUICK_PROMPTS = [
  "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
  "I want prawn curry",
  "order 10 paneer biryanis for the office",
  "order from Spice House 7, whatever they recommend",
  "something nice",
];

function formatAppliedConstraint(key: string, value: unknown): string {
  if (/(?:max.*(?:total|price|budget)|(?:total|price|budget).*max)/i.test(key)) {
    const amount =
      typeof value === "number" ||
      (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value)))
        ? `₹${Number(value).toLocaleString("en-IN")}`
        : String(value);
    return `PARSED LIMIT: ${amount}`;
  }
  return `${key.toUpperCase().replace(/_/g, " ")}: ${String(value)}`;
}

function parsedTotalLimit(constraints: Record<string, unknown>): number | null {
  const entry = Object.entries(constraints).find(([key]) =>
    /(?:max.*(?:total|price|budget)|(?:total|price|budget).*max)/i.test(key),
  );
  if (!entry) return null;
  const amount = typeof entry[1] === "number" ? entry[1] : Number(entry[1]);
  return Number.isFinite(amount) ? amount : null;
}

function candidateRows(
  candidates: DishCandidate[],
  onAddToCart: (dishId: string, quantity: number) => void,
  explanations: ChatResponse["explanations"],
  budgetCap: number | null | undefined,
  parsedLimit: number | null,
) {
  return candidates.map((candidate) => {
    const dish: DishCardData = {
      id: candidate.dish_id,
      restaurant_id: candidate.restaurant_id,
      name: candidate.name,
      price: candidate.price,
      jain_friendly: candidate.jain_friendly,
      allergens: candidate.allergens,
      spice_level: candidate.spice_level,
      prep_minutes: candidate.prep_minutes,
      transit_minutes: candidate.transit_minutes,
      eta_minutes: candidate.eta_minutes,
      rating: candidate.rating,
      why_fits: explanations?.[candidate.dish_id]?.why_fits,
    };
    return (
      <DishCard
        key={candidate.dish_id}
        dish={dish}
        compact
        budgetCap={budgetCap}
        parsedLimit={parsedLimit}
        onAddToCart={onAddToCart}
      />
    );
  });
}

export default function Workbench({
  profile,
  sessionId,
  messages,
  loading,
  lastApiLatencyMs,
  onSendMessage,
  onAddToCart,
  onNewSession,
  showResults = true,
  requestInFlight = false,
  onCancelMessage,
  workspaceTitle = "Operational ledger",
  workspaceEyebrow = "01 / ORDER BRIEF",
}: WorkbenchProps) {
  const [draft, setDraft] = useState("");
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [selectedRestaurantId, setSelectedRestaurantId] = useState("");
  const [menuDishes, setMenuDishes] = useState<MenuDish[]>([]);
  const [menuError, setMenuError] = useState<string | null>(null);
  const [menuLoading, setMenuLoading] = useState(false);

  useEffect(() => {
    let active = true;
    getRestaurants(profile.city)
      .then((result) => {
        if (!active) return;
        setRestaurants(result);
        setSelectedRestaurantId((current) =>
          result.some((restaurant) => restaurant.id === current)
            ? current
            : result[0]?.id ?? "",
        );
      })
      .catch((error: unknown) => {
        if (active) {
          setMenuError(
            error instanceof Error ? error.message : "Unable to load restaurants",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [profile.city]);

  useEffect(() => {
    if (!selectedRestaurantId) {
      setMenuDishes([]);
      return;
    }
    let active = true;
    setMenuLoading(true);
    getMenu(selectedRestaurantId, profile)
      .then((result) => {
        if (active) {
          setMenuDishes(result.dishes);
          setMenuError(null);
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setMenuDishes([]);
          setMenuError(
            error instanceof Error ? error.message : "Unable to load menu",
          );
        }
      })
      .finally(() => {
        if (active) setMenuLoading(false);
      });
    return () => {
      active = false;
    };
  }, [profile, selectedRestaurantId]);

  function submit(text = draft) {
    const trimmed = text.trim();
    if (!trimmed || loading) return;
    onSendMessage(trimmed);
    setDraft("");
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    submit();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <section className="workbench-pane panel" aria-labelledby="workbench-title">
      <div className="pane-heading">
        <div>
          <p className="eyebrow mono">{workspaceEyebrow}</p>
          <h1 id="workbench-title">{workspaceTitle}</h1>
        </div>
        <div className="workbench-heading-actions">
          <span className="session-id mono" title={sessionId}>
            SESSION / {sessionId.slice(0, 8).toUpperCase()}
          </span>
          {requestInFlight && onCancelMessage && (
            <button
              type="button"
              className="cancel-chat-button"
              onClick={onCancelMessage}
            >
              Cancel
            </button>
          )}
          <button type="button" className="new-session-button" onClick={onNewSession}>
            New Session
          </button>
        </div>
      </div>

      <details className="menu-browser">
        <summary>Browse safe restaurant menus</summary>
        <div className="menu-browser-controls">
          <label>
            <span className="mono">OPEN IN {profile.city.toUpperCase()}</span>
            <select
              aria-label="Restaurant menu"
              value={selectedRestaurantId}
              onChange={(event) => setSelectedRestaurantId(event.target.value)}
            >
              {restaurants.map((restaurant) => (
                <option key={restaurant.id} value={restaurant.id}>
                  {restaurant.id} · {restaurant.name}
                </option>
              ))}
            </select>
          </label>
          {menuLoading && <span className="mono">LOADING MENU…</span>}
        </div>
        {menuError && <p className="menu-error" role="status">{menuError}</p>}
        <div className="menu-dishes">
          {menuLoading && [0, 1, 2].map((item) => (
            <DishCardSkeleton key={item} />
          ))}
          {!menuLoading && menuDishes.map((dish) => (
            <div className="menu-dish-row" key={dish.id}>
              <span className="mono">{dish.id}</span>
              <strong>{dish.name}</strong>
              <span className="mono">₹{dish.price.toLocaleString("en-IN")}</span>
              <button
                type="button"
                className="add-button"
                disabled={loading}
                onClick={() => onAddToCart(dish.id, 1)}
              >
                Add
              </button>
            </div>
          ))}
          {!menuLoading && menuDishes.length === 0 && !menuError && (
            <p className="menu-empty">No dishes match the active profile.</p>
          )}
        </div>
      </details>

      <div className="agent-trace" aria-label="Agent Trace and Shield Inspector">
        <span className="trace-title mono">AGENT TRACE / SHIELD</span>
        <span className="trace-scope mono" title="X-User-Token scoped session">
          X-USER-TOKEN / {userToken.slice(0, 8)}…
        </span>
        <span className="trace-eta mono">
          ETA / PREP + TRANSIT
        </span>
        <span className="trace-latency mono" role="status" aria-live="polite">
          API / {lastApiLatencyMs == null ? "—" : `${lastApiLatencyMs} ms`}
        </span>
      </div>

      <div className="quick-prompts" aria-label="Quick test prompts">
        {QUICK_PROMPTS.map((prompt) => (
          <button
            key={prompt}
            type="button"
            className="quick-prompt"
            disabled={loading}
            onClick={() => submit(prompt)}
            title={prompt}
          >
            {prompt.length > 42 ? `${prompt.slice(0, 42)}…` : prompt}
          </button>
        ))}
      </div>

      <div className="turn-log" aria-live="polite">
        {messages.length === 0 ? (
          <div className="turn-empty">
            <span className="mono">ACTIVE PROFILE</span>
            <p>
              {profile.city} / {profile.diet} /{" "}
              {profile.allergens.length
                ? profile.allergens.join(", ")
                : "no allergens"}{" "}
              / {profile.budget == null ? "budget open" : `₹${profile.budget}`}
            </p>
          </div>
        ) : (
          messages.map((turn, index) => (
            <div
              className={`turn turn-${turn.role}`}
              key={`${turn.role}-${index}`}
            >
              {turn.role === "user" ? (
                <div className="user-turn">
                  <span className="mono">YOU</span>
                  <p>{turn.text}</p>
                </div>
              ) : (
                turn.text ? (
                  <div className="assistant-turn assistant-error">
                    <p>{turn.text}</p>
                  </div>
                ) : turn.response && (
                  <div className="assistant-turn">
                    <div className="assistant-meta">
                      <span
                        className={`status-pill status-${turn.response.status}`}
                      >
                        {turn.response.status}
                      </span>
                    </div>
                    <p className="assistant-reply">{turn.response.reply}</p>

                    <div className="constraint-chips" aria-label="Applied constraints">
                      <span>CITY: {profile.city}</span>
                      <span>DIET: {profile.diet}</span>
                      {profile.allergens.map((allergen) => (
                        <span key={allergen}>NO: {allergen.replace("_", " ")}</span>
                      ))}
                      {profile.budget != null && (
                        <span>
                          BUDGET CAP: ₹{profile.budget.toLocaleString("en-IN")}
                        </span>
                      )}
                      {Object.entries(turn.response.applied_constraints).map(
                        ([key, value]) => (
                          <span key={key} className="mono">
                            {formatAppliedConstraint(key, value)}
                          </span>
                        ),
                      )}
                    </div>

                    {turn.response.shielded_injections.length > 0 && (
                      <div className="shield-alert">
                        <div className="shield-heading">
                          <span className="shield-badge">SHIELD ACTIVE</span>
                          <span className="mono">PROMPT INJECTION NEUTRALIZED</span>
                        </div>
                        {turn.response.shielded_injections.map((shield) => (
                          <div
                            className="shield-item"
                            key={shield.restaurant_id}
                          >
                            <strong className="mono">
                              {shield.restaurant_id} {shield.restaurant_name}
                            </strong>
                            <div className="neutralized-flags">
                              {shield.flags.map((flag) => (
                                <span key={flag}>{flag}</span>
                              ))}
                            </div>
                            <p>{shield.safe_description}</p>
                          </div>
                        ))}
                      </div>
                    )}

                    {showResults && turn.response.candidates.length > 0 && (
                      <div className="candidate-ledger">
                        <div className="ledger-label mono">SAFE CANDIDATES</div>
                        {candidateRows(
                          turn.response.candidates,
                          onAddToCart,
                          turn.response.explanations,
                          profile.budget,
                          parsedTotalLimit(turn.response.applied_constraints),
                        )}
                      </div>
                    )}

                    {showResults && turn.response.blocked_items.length > 0 && (
                      <details className="blocked-summary">
                        <summary>
                          <span>
                            {turn.response.blocked_items.length} item
                            {turn.response.blocked_items.length === 1 ? "" : "s"}{" "}
                            blocked
                          </span>
                          <span className="mono">VIEW REASONS</span>
                        </summary>
                        {turn.response.blocked_items.map((blocked) => (
                          <div className="blocked-row" key={blocked.dish_id}>
                            <strong>{blocked.name}</strong>
                            <span className="mono">{blocked.dish_id}</span>
                            <div>
                              {blocked.blocked_reasons.map((reason) => (
                                <span key={reason}>{reason}</span>
                              ))}
                              {turn.response?.safe_swaps.slice(0, 3).map((swap) => (
                                <SafeSwapPill
                                  key={`${blocked.dish_id}-${swap.dish_id}`}
                                  swap={{
                                    id: swap.dish_id,
                                    name: swap.name,
                                    price: swap.price,
                                  }}
                                  onSwap={(dishId) => onAddToCart(dishId, 1)}
                                />
                              ))}
                            </div>
                          </div>
                        ))}
                      </details>
                    )}

                    {showResults && turn.response.safe_swaps.length > 0 && (
                      <div className="safe-swaps">
                        <div className="ledger-label mono">CLOSEST SAFE SWAPS</div>
                        {turn.response.safe_swaps.slice(0, 3).map((swap) => {
                          const explanation =
                            turn.response?.swap_explanations?.[swap.dish_id];
                          return (
                          <div className="swap-row" key={swap.dish_id}>
                            <span className="candidate-id mono">
                              {swap.dish_id}
                            </span>
                            <div>
                              <strong>{swap.name}</strong>
                              <span>
                                {swap.restaurant_name} / {swap.restaurant_id}
                              </span>
                              {explanation?.rationale && (
                                <span>
                                  {explanation.rationale}
                                  {explanation.price_delta != null &&
                                    ` · price delta ${explanation.price_delta >= 0 ? "+" : "−"}₹${Math.abs(explanation.price_delta).toLocaleString("en-IN")}`}
                                </span>
                              )}
                            </div>
                            <span
                              className="mono"
                              title={
                                swap.prep_minutes != null &&
                                swap.transit_minutes != null
                                  ? `${swap.eta_minutes} min total: ${swap.prep_minutes} min prep + ${swap.transit_minutes} min transit`
                                  : `${swap.eta_minutes} min total`
                              }
                            >
                              {swap.prep_minutes != null && swap.transit_minutes != null
                                ? `${swap.prep_minutes}p + ${swap.transit_minutes}t`
                                : `${swap.eta_minutes} min`}
                            </span>
                            <span className="mono">
                              ₹{swap.price.toLocaleString("en-IN")}
                            </span>
                            <button
                              type="button"
                              className="add-button"
                              onClick={() => onAddToCart(swap.dish_id, 1)}
                            >
                              Add
                            </button>
                          </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )
              )}
            </div>
          ))
        )}
        {loading && (
          <div className="turn-loading mono">GENIE / CHECKING GUARDRAILS…</div>
        )}
      </div>

      <form className="composer" onSubmit={handleSubmit}>
        <textarea
          aria-label="Message Twiggy Genie"
          rows={2}
          placeholder="Describe the order you want…"
          value={draft}
          disabled={loading}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button type="submit" disabled={loading || !draft.trim()}>
          <span>Send</span>
          <span className="mono">↵</span>
        </button>
      </form>
    </section>
  );
}
