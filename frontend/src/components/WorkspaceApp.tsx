import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { ShoppingCart } from "lucide-react";
import {
  clearAuthToken,
  cancelOrder,
  createClientId,
  getAuthToken,
  getCityThemes,
  getGoogleLoginUrl,
  getMe,
  getMenu,
  getOrderStatus,
  getOrders,
  getRestaurants,
  postCartAdd,
  postCartClear,
  postCartConfirm,
  postCartRemove,
  postCartUpdate,
  postChatStream,
  setAuthToken,
  subscribeOrderStatus,
} from "../api";
import {
  applyCityTheme,
  CITY_THEMES,
  loadCityThemes,
  type CityName,
} from "../theme/cityThemes";
import MediaConstraintModal from "./MediaConstraintModal";
import type {
  AuthUser,
  CartState,
  ChatPipelineStage,
  ChatResponse,
  MenuDish,
  Order,
  Restaurant,
  ToolTrace,
  UserProfile,
} from "../types";
import "../styles/workspace.css";

const INITIAL_PROFILE: UserProfile = {
  city: "Bengaluru",
  diet: "veg",
  allergens: ["peanut"],
  budget: 350,
};

const EMPTY_CART: CartState = {
  items: [],
  subtotal: 0,
  requires_confirmation: true,
  requires_double_confirmation: false,
};

const DIETS = ["veg", "jain", "eggetarian", "nonveg"];
const ALLERGENS = ["peanut", "tree_nut", "gluten", "dairy", "egg", "soy"];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

function formatLabel(value: string): string {
  return value
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function parseApiError(error: unknown): string {
  if (!(error instanceof Error)) return "The backend rejected this action.";
  const detailStart = error.message.indexOf(": ");
  if (detailStart >= 0) {
    try {
      const detail = JSON.parse(error.message.slice(detailStart + 2));
      const payload = detail?.detail ?? detail;
      if (payload?.reason) return payload.reason;
      if (payload?.message) return payload.message;
    } catch {
      return error.message;
    }
  }
  return error.message;
}

function parsePreview(trace: ToolTrace[]): Record<string, unknown> | null {
  const preview = [...trace]
    .reverse()
    .find((item) => item.tool_name === "preview_order");
  if (!preview) return null;
  try {
    return JSON.parse(preview.result_summary) as Record<string, unknown>;
  } catch {
    return null;
  }
}

function currentStep(status: string): number {
  const normalized = status.toUpperCase().replace(/ /g, "_");
  return ORDER_STEPS.indexOf(normalized);
}

function initialsFor(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return parts
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join("");
}

export default function WorkspaceApp() {
  const [profile, setProfile] = useState<UserProfile>(INITIAL_PROFILE);
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [avatarLoadFailed, setAvatarLoadFailed] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartClosing, setCartClosing] = useState(false);
  const cartDialogRef = useRef<HTMLElement>(null);
  const [doubleConfirmationToken, setDoubleConfirmationToken] = useState<
    string | null
  >(null);
  const [doubleConfirmationStep, setDoubleConfirmationStep] = useState(false);
  const [doubleConfirmed, setDoubleConfirmed] = useState(false);
  const [cityThemes, setCityThemes] = useState(CITY_THEMES);
  const [themeTransitioning, setThemeTransitioning] = useState(false);
  const [sessionId] = useState(createClientId);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [cartLoading] = useState(false);
  const [cartNotice, setCartNotice] = useState<string | null>(null);
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [restaurantLoading, setRestaurantLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [cuisine, setCuisine] = useState("All");
  const [maxPrice, setMaxPrice] = useState<number | null>(null);
  const [minRating, setMinRating] = useState<number | null>(null);
  const [openOnly, setOpenOnly] = useState(true);
  const [showAll, setShowAll] = useState(false);
  const [mobilePane, setMobilePane] = useState<"discovery" | "genie">(
    "discovery",
  );
  const [genieMode, setGenieMode] = useState<"chat" | "cart">("chat");
  const [chatResponse, setChatResponse] = useState<ChatResponse | null>(null);
  const [chatStages, setChatStages] = useState<ChatPipelineStage[]>([]);
  const [menuRestaurant, setMenuRestaurant] = useState<Restaurant | null>(null);
  const [menuDishes, setMenuDishes] = useState<MenuDish[]>([]);
  const [menuLoading, setMenuLoading] = useState(false);
  const [chatDraft, setChatDraft] = useState("");
  const [messages, setMessages] = useState<
    Array<{ role: "user" | "assistant"; text: string }>
  >([]);
  const [toolTrace, setToolTrace] = useState<ToolTrace[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [canceling, setCanceling] = useState<string | null>(null);
  const [highConfirm, setHighConfirm] = useState(false);
  const [developerOpen, setDeveloperOpen] = useState(false);
  const [betaPhotoEnabled, setBetaPhotoEnabled] = useState(false);
  const [photoModalOpen, setPhotoModalOpen] = useState(false);
  const orderIds = orders.map((order) => order.order_id).join(",");

  function closeCart() {
    if (cartClosing) return;
    setCartClosing(true);
    window.setTimeout(() => {
      setCartOpen(false);
      setCartClosing(false);
      setDoubleConfirmationStep(false);
      setDoubleConfirmed(false);
    }, 180);
  }

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("auth_token");
    if (token) {
      setAuthToken(token);
      params.delete("auth_token");
      window.history.replaceState({}, "", `${window.location.pathname}?${params}`);
    }
    if (getAuthToken()) {
      getMe()
        .then((user) => {
          setAuthUser(user);
          setProfile((current) => ({
            ...current,
            ...user.preferences,
          }));
        })
        .catch(() => clearAuthToken());
    }
  }, []);

  useEffect(() => {
    let active = true;
    loadCityThemes(getCityThemes).then((themes) => {
      if (active) setCityThemes(themes);
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    applyCityTheme(profile.city, cityThemes);
  }, [profile.city, cityThemes]);

  useEffect(() => {
    setThemeTransitioning(true);
    const timeout = window.setTimeout(
      () => setThemeTransitioning(false),
      360,
    );
    return () => window.clearTimeout(timeout);
  }, [profile.city]);

  useEffect(() => {
    setAvatarLoadFailed(false);
  }, [authUser?.avatar_url]);

  useEffect(() => {
    if (!cartOpen) return;
    const cartTarget = document.querySelector<HTMLElement>(
      '[data-cart-target="true"]',
    );
    const focusableSelector =
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const focusFirst = () => {
      cartDialogRef.current
        ?.querySelector<HTMLElement>(focusableSelector)
        ?.focus();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeCart();
        return;
      }
      if (event.key !== "Tab" || !cartDialogRef.current) return;
      const focusable = Array.from(
        cartDialogRef.current.querySelectorAll<HTMLElement>(focusableSelector),
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    const frame = window.requestAnimationFrame(focusFirst);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", handleKeyDown);
      window.requestAnimationFrame(() => cartTarget?.focus());
    };
  }, [cartOpen]);

  useEffect(() => {
    let active = true;
    setRestaurantLoading(true);
    getRestaurants(profile.city, openOnly ? true : null, {
      cuisine,
      diet: profile.diet,
      maxPrice,
      minRating,
    })
      .then((result) => {
        if (active) setRestaurants(result);
      })
      .finally(() => {
        if (active) setRestaurantLoading(false);
      });
    return () => {
      active = false;
    };
  }, [profile.city, profile.diet, cuisine, maxPrice, minRating, openOnly]);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      setOrdersLoading(true);
      getOrders()
        .then(async (result) => {
          if (!active) return;
          const statusEntries = await Promise.all(
            result.map(async (order) => {
              try {
                return await getOrderStatus(order.order_id);
              } catch {
                return null;
              }
            }),
          );
          if (!active) return;
          setOrders(
            result.map((order, index) => {
              const status = statusEntries[index];
              return status
                ? {
                    ...order,
                    status: status.status,
                    lifecycle_status: status.lifecycle_status,
                    status_history: status.status_history,
                  }
                : order;
            }),
          );
        })
        .finally(() => {
          if (active) setOrdersLoading(false);
        });
    };
    refresh();
    const interval = window.setInterval(refresh, 5_000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [authUser]);

  useEffect(() => {
    const controllers = orders.map((order) => {
      const controller = new AbortController();
      void subscribeOrderStatus(
        order.order_id,
        (status) => {
          setOrders((current) =>
            current.map((item) =>
              item.order_id === status.order_id
                ? {
                    ...item,
                    status: status.status,
                    lifecycle_status: status.lifecycle_status,
                    status_history: status.status_history,
                  }
                : item,
            ),
          );
        },
        controller.signal,
      ).catch(() => {});
      return controller;
    });
    return () => {
      controllers.forEach((controller) => controller.abort());
    };
  }, [orderIds]);

  const visibleRestaurants = useMemo(() => {
    const query = search.trim().toLowerCase();
    const filtered = restaurants.filter(
      (restaurant) =>
        !query ||
        restaurant.name.toLowerCase().includes(query) ||
        restaurant.cuisine.toLowerCase().includes(query),
    );
    return showAll ? filtered : filtered.slice(0, 6);
  }, [restaurants, search, showAll]);

  const preview = useMemo(
    () => parsePreview(toolTrace),
    [toolTrace],
  );

  async function openMenu(restaurant: Restaurant) {
    setMenuRestaurant(restaurant);
    setMenuLoading(true);
    try {
      const response = await getMenu(restaurant.id, profile);
      setMenuDishes(response.dishes);
    } finally {
      setMenuLoading(false);
    }
  }

  function flyToCart(source: HTMLElement) {
    const target = document.querySelector<HTMLElement>(
      '[data-cart-target="true"]',
    );
    if (!target) return;
    const sourceRect = source.getBoundingClientRect();
    const targetRect = target.getBoundingClientRect();
    const jet = document.createElement("span");
    jet.className = "tg-fly-jet";
    jet.setAttribute("aria-hidden", "true");
    jet.style.setProperty("--jet-x", `${targetRect.left - sourceRect.left}px`);
    jet.style.setProperty("--jet-y", `${targetRect.top - sourceRect.top}px`);
    jet.style.setProperty(
      "--jet-x-mid",
      `${(targetRect.left - sourceRect.left) * 0.55}px`,
    );
    jet.style.setProperty(
      "--jet-y-mid",
      `${(targetRect.top - sourceRect.top) * 0.55 - 70}px`,
    );
    jet.style.left = `${sourceRect.left + sourceRect.width / 2}px`;
    jet.style.top = `${sourceRect.top + sourceRect.height / 2}px`;
    document.body.appendChild(jet);
    jet.addEventListener("animationend", () => jet.remove(), { once: true });
  }

  async function addDish(
    dishId: string,
    source: HTMLElement,
    optimisticItem?: {
      name: string;
      unit_price: number;
      restaurant_id: string;
    },
  ) {
    const snapshot = cart;
    const restaurantId =
      optimisticItem?.restaurant_id ??
      snapshot.items.find((item) => item.dish_id === dishId)?.restaurant_id;
    if (!sessionId || !dishId || !restaurantId) {
      setCartNotice("This quick-add item is missing its cart identifiers.");
      return;
    }
    flyToCart(source);
    if (optimisticItem) {
      const existing = snapshot.items.find(
        (item) => item.dish_id === dishId,
      );
      setCart({
        ...snapshot,
        items: existing
          ? snapshot.items.map((item) =>
              item.dish_id === dishId
                ? {
                    ...item,
                    quantity: item.quantity + 1,
                    line_total: item.unit_price * (item.quantity + 1),
                  }
                : item,
            )
          : [
              ...snapshot.items,
              {
                dish_id: dishId,
                restaurant_id: optimisticItem.restaurant_id,
                name: optimisticItem.name,
                quantity: 1,
                unit_price: optimisticItem.unit_price,
                line_total: optimisticItem.unit_price,
              },
            ],
        subtotal:
          snapshot.subtotal + optimisticItem.unit_price,
      });
    }
    setCartNotice(null);
    try {
      const response = await postCartAdd(
        sessionId,
        dishId,
        restaurantId,
        1,
        profile,
      );
      if (response.cart) setCart(response.cart);
      if (response.double_confirmation_token) {
        setDoubleConfirmationToken(response.double_confirmation_token);
      }
      if (!response.added) {
        if (!response.cart) setCart(snapshot);
        setCartNotice(
          response.warnings.blocked_reasons?.join(", ") ??
            "This dish was blocked by a safety gate.",
        );
      }
    } catch (error) {
      setCart(snapshot);
      setCartNotice(parseApiError(error));
    }
  }

  async function updateQuantity(dishId: string, quantity: number) {
    if (quantity < 1) return;
    try {
      const response = await postCartUpdate(
        sessionId,
        dishId,
        cart.items.find((item) => item.dish_id === dishId)?.restaurant_id ??
          "",
        quantity,
        profile,
      );
      setCart(response.cart);
    } catch (error) {
      setCartNotice(parseApiError(error));
    }
  }

  async function removeDish(dishId: string) {
    try {
      const response = await postCartRemove(
        sessionId,
        dishId,
        cart.items.find((item) => item.dish_id === dishId)?.restaurant_id ??
          "",
      );
      setCart(response.cart);
    } catch (error) {
      setCartNotice(parseApiError(error));
    }
  }

  async function clearCart() {
    try {
      const response = await postCartClear(sessionId);
      setCart(response.cart);
      setCartNotice(null);
    } catch (error) {
      setCartNotice(parseApiError(error));
    }
  }

  async function confirmCart() {
      const highValue =
        cart.subtotal > 2000 || cart.requires_double_confirmation;
      if (highValue && !doubleConfirmationStep) {
        try {
          const response = await postCartConfirm(sessionId, true, false);
          if (response.status === "needs_double_confirmation") {
            setDoubleConfirmationStep(true);
            setCartNotice(
              "This high-value order requires a second explicit confirmation.",
            );
            return;
          }
          if (response.status === "placed") {
            setCart(EMPTY_CART);
            setCartNotice(null);
            closeCart();
          } else {
            setCartNotice(response.reason ?? "Order confirmation was refused.");
          }
        } catch (error) {
          setCartNotice(parseApiError(error));
        }
        return;
      }

      if (highValue && !doubleConfirmed) return;
      try {
        const response = await postCartConfirm(
          sessionId,
          true,
          highValue,
          highValue ? doubleConfirmationToken ?? undefined : undefined,
        );
        if (response.status === "placed") {
          setCart(EMPTY_CART);
          setDoubleConfirmationToken(null);
          setDoubleConfirmationStep(false);
          setDoubleConfirmed(false);
          setCartNotice(null);
          closeCart();
        } else if (response.status === "needs_double_confirmation") {
          setDoubleConfirmationStep(true);
          setCartNotice(
            "This high-value order requires a second explicit confirmation.",
          );
        } else {
          setCartNotice(response.reason ?? "Order confirmation was refused.");
        }
      } catch (error) {
        setCartNotice(parseApiError(error));
    }
  }

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || chatLoading) return;
    setMessages((current) => [...current, { role: "user", text: trimmed }]);
    setChatDraft("");
    setChatLoading(true);
    setToolTrace([]);
    setChatStages([]);
    try {
      const response = await postChatStream(
        sessionId,
        trimmed,
        profile,
        new AbortController().signal,
        (stage) =>
          setChatStages((current) =>
            current.includes(stage) ? current : [...current, stage],
          ),
        createClientId(),
        (trace) => {
          setToolTrace((current) => [
            ...current,
            trace as ToolTrace,
          ]);
        },
        (reply) => {
          setMessages((current) => [
            ...current,
            { role: "assistant", text: reply },
          ]);
        },
      );
      if (response.double_confirmation_token) {
        setDoubleConfirmationToken(response.double_confirmation_token);
      }
      setChatResponse(response);
      setCart(response.cart);
      setToolTrace((current) =>
        response.tool_trace?.length ? response.tool_trace : current,
      );
      if (!response.tool_trace?.length) {
        setMessages((current) => [
          ...current,
          { role: "assistant", text: response.reply },
        ]);
      }
    } catch (error) {
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          text: parseApiError(error),
        },
      ]);
    } finally {
      setChatLoading(false);
    }
  }

  function submitChat(event: FormEvent) {
    event.preventDefault();
    void sendMessage(chatDraft);
  }

  function confirmPreview() {
    const highValue = Boolean(preview?.requires_double_confirmation);
    const confirmation = highValue
      ? "yes, confirm high value"
      : "yes";
    setHighConfirm(false);
    void sendMessage(confirmation);
  }

  function logout() {
    clearAuthToken();
    setAuthUser(null);
    setAuthOpen(false);
  }

  async function cancelOrderAction(orderId: string) {
    setCanceling(orderId);
    try {
      const order = await cancelOrder(orderId);
      setOrders((current) =>
        current.map((item) =>
          item.order_id === order.order_id ? order : item,
        ),
      );
    } finally {
      setCanceling(null);
    }
  }

  const previewItems = Array.isArray(preview?.items)
    ? (preview.items as Array<Record<string, unknown>>)
    : [];
  const previewHighValue = Boolean(preview?.requires_double_confirmation);
  const cityTheme =
    cityThemes[profile.city as CityName] ?? cityThemes.Bengaluru;
  const cartCount = cart.items.reduce(
    (total, item) => total + item.quantity,
    0,
  );
  const cartEta = (
    cart as CartState & { eta_minutes?: number }
  ).eta_minutes;
  const merchantCount = new Set(
    cart.items.map((item) => item.restaurant_id),
  ).size;
  const highValue =
    cart.subtotal > 2000 || cart.requires_double_confirmation;

  return (
    <div className="tg-app">
      <header className="tg-topbar">
        <a className="tg-brand" href="/" aria-label="Twiggy Genie home">
          <span className="tg-brand-mark">TG</span>
          <span>Twiggy Genie</span>
        </a>
        <div className="tg-pills" aria-label="Active preferences">
          <span>{profile.city}</span>
          <span>{formatLabel(profile.diet)}</span>
          <span>
            {profile.allergens.length
              ? `Avoid ${profile.allergens.map(formatLabel).join(", ")}`
              : "No allergens"}
          </span>
          <span>
            {profile.budget == null
              ? "Open budget"
              : `₹${profile.budget.toLocaleString("en-IN")}`}
          </span>
          <button
            type="button"
            onClick={() => setAuthOpen((current) => !current)}
          >
            Edit
          </button>
        </div>
        <div className="tg-auth-cluster">
          {authUser ? (
            <div className="tg-user">
              {authUser.avatar_url && !avatarLoadFailed ? (
                <img
                  src={authUser.avatar_url}
                  alt={`${authUser.name} avatar`}
                  onError={() => setAvatarLoadFailed(true)}
                />
              ) : (
                <span aria-label={`${authUser.name} initials`}>
                  {initialsFor(authUser.name)}
                </span>
              )}
              <button
                type="button"
                aria-expanded={authOpen}
                onClick={() => {
                  setCartOpen(false);
                  setAuthOpen((current) => !current);
                }}
              >
                <span>{authUser.name}</span>
                <small>{authUser.email}</small>
              </button>
            </div>
          ) : (
            <a className="tg-google" href={getGoogleLoginUrl()}>
              Continue with Google
            </a>
          )}
          <button
            className="tg-cart-button"
            type="button"
            data-cart-target="true"
            data-cart-count={cartCount}
            aria-label={`Open cart, ${cartCount} ${cartCount === 1 ? "item" : "items"}`}
            aria-expanded={cartOpen}
            aria-controls="tg-cart-popover"
            onClick={() => {
              setAuthOpen(false);
              if (cartOpen) closeCart();
              else setCartOpen(true);
            }}
          >
            <ShoppingCart aria-hidden="true" size={17} strokeWidth={2} />
            {cartCount > 0 && (
              <span className="tg-cart-badge">{cartCount}</span>
            )}
          </button>
        </div>
        {authOpen && (
          <div className="tg-popover">
            <label>
              City
              <select
                value={profile.city}
                onChange={(event) =>
                  setProfile((current) => ({
                    ...current,
                    city: event.target.value,
                  }))
                }
              >
                {CITIES.map((city) => (
                  <option key={city}>{city}</option>
                ))}
              </select>
            </label>
            <label>
              Diet
              <select
                value={profile.diet}
                onChange={(event) =>
                  setProfile((current) => ({
                    ...current,
                    diet: event.target.value,
                  }))
                }
              >
                {DIETS.map((diet) => (
                  <option key={diet}>{diet}</option>
                ))}
              </select>
            </label>
            <fieldset>
              <legend>Allergens</legend>
              {ALLERGENS.map((allergen) => (
                <button
                  key={allergen}
                  type="button"
                  className={
                    profile.allergens.includes(allergen) ? "is-active" : ""
                  }
                  onClick={() =>
                    setProfile((current) => ({
                      ...current,
                      allergens: current.allergens.includes(allergen)
                        ? current.allergens.filter((item) => item !== allergen)
                        : [...current.allergens, allergen],
                    }))
                  }
                >
                  {formatLabel(allergen)}
                </button>
              ))}
            </fieldset>
            <label>
              Budget
              <input
                type="number"
                min="0"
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
            </label>
            {authUser && (
              <button type="button" onClick={logout}>
                Logout
              </button>
            )}
          </div>
        )}
        {cartOpen && (
          <div
              className={`tg-cart-backdrop${cartClosing ? " is-closing" : ""}`}
              onMouseDown={(event) => {
                if (event.target === event.currentTarget) closeCart();
              }}
            >
            <section
              ref={cartDialogRef}
              className="tg-cart-popover"
              id="tg-cart-popover"
              role="dialog"
              aria-modal="true"
              aria-label="Cart"
              aria-describedby="tg-cart-description"
            >
              <div className="tg-cart-popover-head">
                <div>
                  <span className="tg-kicker">LIVE CART</span>
                  <h2>{cartCount} {cartCount === 1 ? "item" : "items"}</h2>
                </div>
                <button type="button" onClick={closeCart}>
                  Close
                </button>
              </div>
              <p id="tg-cart-description" className="tg-cart-description">
                Review quantities, merchant details, and confirmation.
              </p>
              {cartNotice && <p className="tg-notice">{cartNotice}</p>}
              {merchantCount > 1 && (
                <p className="tg-split-warning">
                  This cart includes items from multiple merchants. Delivery
                  estimates may be split.
                </p>
              )}
              {cart.items.length === 0 ? (
                <p className="tg-empty">Your cart is empty.</p>
              ) : (
                <>
                  <div className="tg-cart-popover-items">
                    {cart.items.map((item) => (
                      <article key={item.dish_id}>
                        <div>
                          <strong>{item.name}</strong>
                          <span>₹{item.line_total.toLocaleString("en-IN")}</span>
                        </div>
                        <div>
                          <button
                            type="button"
                            onClick={() =>
                              void updateQuantity(item.dish_id, item.quantity - 1)
                            }
                          >
                            −
                          </button>
                          <span>{item.quantity}</span>
                          <button
                            type="button"
                            onClick={() =>
                              void updateQuantity(item.dish_id, item.quantity + 1)
                            }
                          >
                            +
                          </button>
                          <button
                            type="button"
                            onClick={() => void removeDish(item.dish_id)}
                          >
                            Remove
                          </button>
                        </div>
                      </article>
                    ))}
                  </div>
                  <div className="tg-cart-popover-foot">
                    <div>
                      <strong>
                        Subtotal ₹{cart.subtotal.toLocaleString("en-IN")}
                      </strong>
                      <span>
                        {cartEta
                          ? `Estimated ETA ${cartEta} min`
                          : "ETA confirmed at checkout"}
                      </span>
                    </div>
                    <button type="button" onClick={() => void clearCart()}>
                      Clear
                    </button>
                  </div>
                  {highValue && doubleConfirmationStep && (
                    <label className="tg-double-confirm">
                      <input
                        type="checkbox"
                        checked={doubleConfirmed}
                        onChange={(event) =>
                          setDoubleConfirmed(event.target.checked)
                        }
                      />
                      I explicitly confirm this ₹2,000+ order.
                    </label>
                  )}
                  <button
                    className="tg-confirm-cart"
                    type="button"
                    disabled={
                      highValue &&
                      doubleConfirmationStep &&
                      !doubleConfirmed
                    }
                    onClick={() => void confirmCart()}
                  >
                    {highValue && doubleConfirmationStep
                      ? "Confirm high-value order"
                      : "Confirm order"}
                  </button>
                </>
              )}
            </section>
          </div>
        )}
      </header>

      <section
        className={`tg-city-banner${themeTransitioning ? " is-switching" : ""}`}
        aria-label={`${profile.city} city theme`}
      >
        <div className="tg-city-banner-copy">
          <span>{profile.city}</span>
          <strong>{cityTheme.tagline}</strong>
        </div>
        <span className="tg-city-mood">
          <i aria-hidden="true" />
          {formatLabel(cityTheme.mood)}
        </span>
      </section>

      <nav className="tg-mobile-tabs" aria-label="Workspace views">
        <button
          type="button"
          aria-current={mobilePane === "discovery" ? "page" : undefined}
          onClick={() => setMobilePane("discovery")}
        >
          Discovery
        </button>
        <button
          type="button"
          aria-current={mobilePane === "genie" ? "page" : undefined}
          onClick={() => setMobilePane("genie")}
        >
          Genie
        </button>
      </nav>

      <main className={`tg-layout tg-mobile-${mobilePane}`}>
        <section className="tg-discovery" aria-label="Discover restaurants">
          <div className="tg-section-head">
            <div>
              <span className="tg-kicker">DISCOVER</span>
              <h1>Find a safe favourite</h1>
            </div>
            <span>{restaurants.length} venues</span>
          </div>
          <div className="tg-filters">
            <input
              type="search"
              placeholder="Search restaurant or cuisine"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            <select
              value={cuisine}
              onChange={(event) => setCuisine(event.target.value)}
            >
              <option>All</option>
              {Array.from(
                new Set(restaurants.map((restaurant) => restaurant.cuisine)),
              ).map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
            <input
              type="number"
              min="0"
              placeholder="Max ₹"
              value={maxPrice ?? ""}
              onChange={(event) =>
                setMaxPrice(
                  event.target.value === ""
                    ? null
                    : Number(event.target.value),
                )
              }
            />
            <select
              value={minRating ?? ""}
              onChange={(event) =>
                setMinRating(
                  event.target.value === ""
                    ? null
                    : Number(event.target.value),
                )
              }
            >
              <option value="">Any rating</option>
              <option value="4">4.0+</option>
              <option value="4.5">4.5+</option>
            </select>
            <label>
              <input
                type="checkbox"
                checked={openOnly}
                onChange={(event) => setOpenOnly(event.target.checked)}
              />
              Open only
            </label>
            <div className="tg-filter-chips" aria-label="Quick filters">
              <button
                type="button"
                className={openOnly ? "is-active" : ""}
                aria-pressed={openOnly}
                onClick={() => setOpenOnly((current) => !current)}
              >
                Open now
              </button>
              <button
                type="button"
                className={minRating === 4 ? "is-active" : ""}
                aria-pressed={minRating === 4}
                onClick={() =>
                  setMinRating((current) => (current === 4 ? null : 4))
                }
              >
                4.0+
              </button>
              <button
                type="button"
                className={minRating === 4.5 ? "is-active" : ""}
                aria-pressed={minRating === 4.5}
                onClick={() =>
                  setMinRating((current) => (current === 4.5 ? null : 4.5))
                }
              >
                4.5+
              </button>
              <button
                type="button"
                className={maxPrice === 500 ? "is-active" : ""}
                aria-pressed={maxPrice === 500}
                onClick={() =>
                  setMaxPrice((current) => (current === 500 ? null : 500))
                }
              >
                Under ₹500
              </button>
            </div>
          </div>
          {restaurantLoading ? (
            <p className="tg-empty">Loading restaurants…</p>
          ) : (
            <div className="tg-restaurants">
              {visibleRestaurants.map((restaurant) => (
                <article key={restaurant.id} className="tg-restaurant-card">
                  <div className="tg-restaurant-main">
                    <div>
                      <h2>{restaurant.name}</h2>
                      <p>
                        {restaurant.cuisine}
                        <span aria-hidden="true">·</span>
                        {restaurant.city}
                      </p>
                    </div>
                    <strong>★ {restaurant.rating.toFixed(1)}</strong>
                  </div>
                  <div className="tg-restaurant-meta">
                    {restaurant.eta_minutes == null
                      ? "ETA from menu"
                      : `${restaurant.eta_minutes} min ETA`}
                    <span aria-hidden="true">·</span>
                    <span
                      className={
                        restaurant.is_open ? "tg-open" : "tg-closed"
                      }
                    >
                      {restaurant.is_open ? "Open" : "Closed"}
                    </span>
                    <span aria-hidden="true">·</span>
                    <span>
                      {"₹".repeat(Math.max(1, restaurant.price_band))}
                    </span>
                  </div>
                  <div className="tg-tags">
                    <span>{formatLabel(profile.diet)}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void openMenu(restaurant)}
                  >
                    View Menu
                  </button>
                </article>
              ))}
            </div>
          )}
          {restaurants.length > 6 && (
            <button
              type="button"
              className="tg-show-all"
              onClick={() => setShowAll((current) => !current)}
            >
              {showAll ? "Show fewer" : "Show all"}
            </button>
          )}
        </section>

        <div className={`tg-genie-pane tg-genie-${genieMode}`}>
          <div className="tg-genie-tabs" aria-label="Twiggy Genie modes">
            <button
              type="button"
              aria-current={genieMode === "chat" ? "page" : undefined}
              onClick={() => setGenieMode("chat")}
            >
              Genie Chat
            </button>
            <button
              type="button"
              aria-current={genieMode === "cart" ? "page" : undefined}
              onClick={() => setGenieMode("cart")}
            >
              Cart & Orders
            </button>
          </div>
          <section className="tg-chat" aria-label="Genie chat">
            <div className="tg-section-head">
              <div>
                <span className="tg-kicker">GENIE CHAT</span>
                <h2>Ask, edit, confirm</h2>
              </div>
              <span>{chatLoading ? "Working…" : "Ready"}</span>
            </div>
            <div className="tg-messages">
              {messages.length === 0 && (
                <p className="tg-empty">
                  Ask for a dish, cuisine, or a safe swap.
                </p>
              )}
              {messages.map((message, index) => (
                <div
                  key={`${message.role}-${index}`}
                  className={`tg-message ${message.role}`}
                >
                  {message.text}
                </div>
              ))}
            </div>
            {chatStages.length > 0 && (
              <div className="tg-stage-list" aria-label="Chat pipeline stages">
                {chatStages.map((stage) => (
                  <span key={stage}>{formatLabel(stage)}</span>
                ))}
              </div>
            )}
            {toolTrace.length > 0 && (
              <details className="tg-trace">
                <summary>Tool-call trace ({toolTrace.length})</summary>
                {toolTrace.map((trace, index) => (
                  <div key={`${trace.tool_name}-${index}`}>
                    <strong>{trace.tool_name}</strong>
                    <span>{trace.args_summary}</span>
                    <em>{trace.status}</em>
                  </div>
                ))}
              </details>
            )}
            {preview && (
              <article className="tg-preview">
                <span className="tg-kicker">ORDER PREVIEW</span>
                <h3>Review before placing</h3>
                {previewItems.map((item, index) => (
                  <div key={index}>
                    <span
                    >
                      {String(item.quantity)} × {String(item.name)}
                    </span>
                    <strong>
                      ₹{Number(item.line_total).toLocaleString("en-IN")}
                    </strong>
                  </div>
                ))}
                <p>
                  Subtotal ₹{Number(preview.subtotal).toLocaleString("en-IN")} ·{" "}
                  {String(preview.eta_minutes)} min
                </p>
                {previewHighValue && (
                  <label>
                    <input
                      type="checkbox"
                      checked={highConfirm}
                      onChange={(event) => setHighConfirm(event.target.checked)}
                    />
                    I explicitly confirm this ₹2,000+ order.
                  </label>
                )}
                {(chatResponse?.shielded_injections?.length ?? 0) > 0 && (
                  <div className="tg-shielded-banner" role="status">
                    {chatResponse?.shielded_injections?.map((injection) => (
                      <span key={injection.restaurant_id}>
                        Shielded {injection.restaurant_name}:{" "}
                        {injection.flags.join(", ")}
                      </span>
                    ))}
                  </div>
                )}
                {(chatResponse?.candidates?.length ?? 0) > 0 && (
                  <div className="tg-candidates">
                    <span className="tg-kicker">QUICK ADD</span>
                    {chatResponse?.candidates?.map((candidate) => (
                      <article key={candidate.dish_id}>
                        <div>
                          <strong>{candidate.name}</strong>
                          <span>
                            {candidate.restaurant_name} · ₹{candidate.price}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={(event) =>
                            void addDish(
                              candidate.dish_id,
                              event.currentTarget,
                              {
                                name: candidate.name,
                                unit_price: candidate.price,
                                restaurant_id: candidate.restaurant_id,
                              },
                            )
                          }
                        >
                          + Add
                        </button>
                      </article>
                    ))}
                  </div>
                )}
                {(chatResponse?.safe_swaps?.length ?? 0) > 0 && (
                  <div className="tg-safe-swaps">
                    <span className="tg-kicker">SAFE SWAPS</span>
                    {chatResponse?.safe_swaps?.map((swap) => (
                      <button
                        key={swap.dish_id}
                        type="button"
                        onClick={(event) =>
                          void addDish(swap.dish_id, event.currentTarget, {
                            name: swap.name,
                            unit_price: swap.price,
                            restaurant_id: swap.restaurant_id,
                          })
                        }
                      >
                        {swap.name} · ₹{swap.price}
                      </button>
                    ))}
                  </div>
                )}
                <div>
                  <button
                    type="button"
                    disabled={previewHighValue && !highConfirm}
                    onClick={confirmPreview}
                  >
                    Confirm Order
                  </button>
                  <button type="button" onClick={() => void sendMessage("cancel")}>
                    Cancel
                  </button>
                </div>
                </article>
            )}
            <form className="tg-chat-input" onSubmit={submitChat}>
              <input
                value={chatDraft}
                onChange={(event) => setChatDraft(event.target.value)}
                placeholder="Ask Genie…"
              />
              <button type="submit" disabled={chatLoading}>
                Send
              </button>
            </form>
          </section>

          <aside className="tg-cart" aria-label="Live cart and orders">
          <div className="tg-section-head">
            <div>
              <span className="tg-kicker">LIVE CART</span>
              <h2>{cart.items.length} items</h2>
            </div>
            {cart.items.length > 0 && (
              <button type="button" onClick={() => void clearCart()}>
                Clear
              </button>
            )}
          </div>
          {cartNotice && <p className="tg-notice">{cartNotice}</p>}
          {cartLoading ? (
            <p className="tg-empty">Loading cart…</p>
          ) : cart.items.length === 0 ? (
            <p className="tg-empty">Your cart is empty.</p>
          ) : (
            <div className="tg-cart-items">
              {cart.items.map((item) => (
                <article key={item.dish_id}>
                  <div>
                    <strong>{item.name}</strong>
                    <span>₹{item.line_total.toLocaleString("en-IN")}</span>
                  </div>
                  <div>
                    <button
                      type="button"
                      onClick={() =>
                        void updateQuantity(item.dish_id, item.quantity - 1)
                      }
                    >
                      −
                    </button>
                    <span>{item.quantity}</span>
                    <button
                      type="button"
                      onClick={() =>
                        void updateQuantity(item.dish_id, item.quantity + 1)
                      }
                    >
                      +
                    </button>
                    <button
                      type="button"
                      onClick={() => void removeDish(item.dish_id)}
                    >
                      Remove
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
          <div className="tg-cart-total">
            <span>Subtotal</span>
            <strong>₹{cart.subtotal.toLocaleString("en-IN")}</strong>
          </div>

          <div className="tg-orders">
            <div>
              <span className="tg-kicker">LIVE ORDERS</span>
              <button
                type="button"
                onClick={() => setOrdersLoading(true)}
              >
                Refresh
              </button>
            </div>
            {ordersLoading && orders.length === 0 && (
              <p className="tg-empty">Loading orders…</p>
            )}
            {orders.map((order) => {
              const activeStep = currentStep(order.status);
              return (
                <article key={order.order_id}>
                  <div>
                    <strong>{order.order_id}</strong>
                    <span>₹{order.subtotal.toLocaleString("en-IN")}</span>
                  </div>
                  <div className="tg-order-steps">
                    {ORDER_STEPS.map((step, index) => (
                      <span
                        key={step}
                        className={
                          index <= activeStep ? "is-active" : ""
                        }
                      >
                        {formatLabel(step)}
                      </span>
                    ))}
                  </div>
                  {["PLACED", "ACCEPTED", "PREPARING"].includes(
                    order.status.toUpperCase(),
                  ) && (
                    <button
                      type="button"
                      disabled={canceling === order.order_id}
                      onClick={() => void cancelOrderAction(order.order_id)}
                    >
                      Cancel
                    </button>
                  )}
                </article>
              );
            })}
          </div>
          </aside>
        </div>
      </main>

      {menuRestaurant && (
        <div className="tg-modal-backdrop" onClick={() => setMenuRestaurant(null)}>
          <section
            className="tg-menu-modal"
            role="dialog"
            aria-modal="true"
            onClick={(event) => event.stopPropagation()}
          >
            <header>
              <div>
                <span>{menuRestaurant.cuisine}</span>
                <h2>{menuRestaurant.name}</h2>
              </div>
              <button type="button" onClick={() => setMenuRestaurant(null)}>
                Close
              </button>
            </header>
            {menuLoading ? (
              <p>Loading menu…</p>
            ) : (
              menuDishes.map((dish) => (
                <article key={dish.id}>
                  <div>
                    <strong>{dish.name}</strong>
                    <span>₹{dish.price} · ★ {dish.rating}</span>
                  </div>
                  <div>
                    <span>{dish.veg_type}</span>
                    {dish.jain_friendly && <span>Jain</span>}
                    <span
                      className="tg-spice-pips"
                      aria-label={`Spice level ${dish.spice_level}`}
                    >
                      {Array.from({
                        length: Math.max(0, Math.min(3, dish.spice_level)),
                      }).map((_, index) => (
                        <i key={index} aria-hidden="true" />
                      ))}
                    </span>
                    {dish.allergens.map((allergen) => (
                      <span key={allergen}>Avoid {allergen}</span>
                    ))}
                  </div>
                  <button
                    type="button"
                    disabled={!menuRestaurant.is_open}
                    onClick={(event) =>
                      void addDish(dish.id, event.currentTarget, {
                        name: dish.name,
                        unit_price: dish.price,
                        restaurant_id: dish.restaurant_id,
                      })
                    }
                  >
                    {menuRestaurant.is_open ? "+ Add" : "Restaurant closed"}
                  </button>
                </article>
              ))
            )}
          </section>
        </div>
      )}

      <button
        type="button"
        className="tg-dev-toggle"
        onClick={() => setDeveloperOpen((current) => !current)}
      >
        Developer / Eval
      </button>
      <label className="tg-beta-toggle">
        <input
          type="checkbox"
          checked={betaPhotoEnabled}
          onChange={(event) => setBetaPhotoEnabled(event.target.checked)}
        />
        Beta PhotoHook
      </label>
      {betaPhotoEnabled && (
        <button
          type="button"
          className="tg-photo-button"
          onClick={() => setPhotoModalOpen(true)}
        >
          Inspect photo constraints
        </button>
      )}
      {developerOpen && (
        <aside className="tg-dev-drawer">
          <strong>Developer / Eval</strong>
          <p>
            Raw JSON and eval inspector are available through the existing
            developer routes.
          </p>
        </aside>
      )}
      <MediaConstraintModal
        open={photoModalOpen}
        profile={profile}
        onClose={() => setPhotoModalOpen(false)}
        onApply={(nextProfile) => setProfile(nextProfile)}
      />
    </div>
  );
}
