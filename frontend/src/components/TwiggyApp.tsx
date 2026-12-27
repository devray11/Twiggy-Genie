import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  AlertTriangle,
  Check,
  Clock,
  LoaderCircle,
  LogOut,
  MessageCircle,
  Minus,
  Package,
  Plus,
  Search,
  Send,
  ShoppingCart,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
  Utensils,
  X,
} from "lucide-react";
import {
  cancelOrder,
  clearAuthToken,
  createClientId,
  getAuthToken,
  getCart,
  getCartItemId,
  getCartItemRestaurantId,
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
  postChat,
  postChatStream,
  isApiNotFound,
  setAuthToken,
} from "../api";
import {
  applyCityTheme,
  CITY_NAMES,
  CITY_THEMES,
  loadCityThemes,
  type CityName,
} from "../theme/cityThemes";
import type {
  AuthUser,
  CartState,
  CartItem,
  ChatPipelineStage,
  ChatResponse,
  MenuDish,
  Order,
  Restaurant,
  ToolTrace,
  UserProfile,
} from "../types";
import "../styles/twiggy.css";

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

function initialsFor(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return parts.length
    ? parts
        .slice(0, 2)
        .map((part) => part.charAt(0).toUpperCase())
        .join("")
    : "?";
}

function parseApiError(error: unknown): string {
  if (isApiNotFound(error)) {
    return "The cart endpoint was not found. The latest cart state was refreshed.";
  }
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

export default function TwiggyApp() {
  const [profile, setProfile] = useState<UserProfile>(INITIAL_PROFILE);
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [sessionId] = useState(createClientId);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [cartLoading, setCartLoading] = useState(true);
  const [cartNotice, setCartNotice] = useState<string | null>(null);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartClosing, setCartClosing] = useState(false);
  const [doubleToken, setDoubleToken] = useState<string | null>(null);
  const [doubleStep, setDoubleStep] = useState(false);
  const [doubleConfirmed, setDoubleConfirmed] = useState(false);
  const cartDialogRef = useRef<HTMLElement>(null);
  const cartTriggerRef = useRef<HTMLButtonElement>(null);

  const [cityThemes, setCityThemes] = useState(CITY_THEMES);
  const [previousTheme, setPreviousTheme] = useState(CITY_THEMES.Bengaluru);
  const [themeTransitioning, setThemeTransitioning] = useState(false);
  const previousCityRef = useRef(INITIAL_PROFILE.city);

  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [restaurantLoading, setRestaurantLoading] = useState(true);
  const [restaurantError, setRestaurantError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [cuisine, setCuisine] = useState("All");
  const [maxPrice, setMaxPrice] = useState<number | null>(null);
  const [maxEta, setMaxEta] = useState<number | null>(null);
  const [minRating, setMinRating] = useState<number | null>(null);
  const [openOnly, setOpenOnly] = useState(true);
  const [showAll, setShowAll] = useState(false);
  const [menuCache, setMenuCache] = useState<Record<string, MenuDish[]>>({});
  const [menuError, setMenuError] = useState<string | null>(null);

  const [menuRestaurant, setMenuRestaurant] = useState<Restaurant | null>(null);
  const [menuDishes, setMenuDishes] = useState<MenuDish[]>([]);
  const [menuLoading, setMenuLoading] = useState(false);

  const [mobilePane, setMobilePane] = useState<"discovery" | "genie">(
    "discovery",
  );
  const [genieView, setGenieView] = useState<"chat" | "orders">("chat");
  const [chatDraft, setChatDraft] = useState("");
  const [messages, setMessages] = useState<
    Array<{ role: "user" | "assistant"; text: string }>
  >([]);
  const [chatResponse, setChatResponse] = useState<ChatResponse | null>(null);
  const [chatStages, setChatStages] = useState<ChatPipelineStage[]>([]);
  const [toolTrace, setToolTrace] = useState<ToolTrace[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [previewConfirmed, setPreviewConfirmed] = useState(false);

  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [canceling, setCanceling] = useState<string | null>(null);

  const closeCart = useCallback(() => {
    setCartClosing(true);
    window.setTimeout(() => {
      setCartOpen(false);
      setCartClosing(false);
      setDoubleStep(false);
      setDoubleConfirmed(false);
    }, 180);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("auth_token");
    if (token) {
      setAuthToken(token);
      params.delete("auth_token");
      const url = `${window.location.pathname}${params.toString() ? `?${params}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", url);
    }
    if (getAuthToken()) {
      getMe()
        .then((user) => {
          setAuthUser(user);
          setProfile((current) => ({ ...current, ...user.preferences }));
        })
        .catch((error: unknown) => {
          clearAuthToken();
          setAuthError(parseApiError(error));
        });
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
    const previousCity = previousCityRef.current;
    if (previousCity !== profile.city) {
      setPreviousTheme(
        cityThemes[previousCity as CityName] ?? CITY_THEMES.Bengaluru,
      );
      setThemeTransitioning(true);
      previousCityRef.current = profile.city;
      const timeout = window.setTimeout(
        () => setThemeTransitioning(false),
        520,
      );
      return () => window.clearTimeout(timeout);
    }
  }, [profile.city, cityThemes]);

  useEffect(() => {
    setAvatarFailed(false);
  }, [authUser?.avatar_url]);

  useEffect(() => {
    let active = true;
    setCartLoading(true);
    getCart(sessionId)
      .then((current) => {
        if (active) setCart(current);
      })
      .catch(async (error: unknown) => {
        if (!active) return;
        const refreshed = await refreshCartAfterNotFound(error);
        if (!active) return;
        if (refreshed) {
          setCart(refreshed);
          setCartNotice("Cart state refreshed from the server.");
        } else {
          setCartNotice(parseApiError(error));
        }
      })
      .finally(() => {
        if (active) setCartLoading(false);
      });
    return () => {
      active = false;
    };
  }, [sessionId]);

  useEffect(() => {
    let active = true;
    setRestaurantLoading(true);
    setRestaurantError(null);
    getRestaurants(profile.city, openOnly ? true : null, {
      cuisine,
      diet: profile.diet,
      maxPrice,
      maxEta,
      minRating,
      excludeAllergens: profile.allergens,
    })
      .then((result) => {
        if (active) setRestaurants(result);
      })
      .catch((error: unknown) => {
        if (active) setRestaurantError(parseApiError(error));
      })
      .finally(() => {
        if (active) setRestaurantLoading(false);
      });
    return () => {
      active = false;
    };
  }, [
    profile.city,
    profile.diet,
    profile.allergens,
    cuisine,
    maxPrice,
    maxEta,
    minRating,
    openOnly,
  ]);

  useEffect(() => {
    if (!cartOpen) return;
    const focusableSelector =
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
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
      if (!focusable.length) return;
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
    const frame = window.requestAnimationFrame(() =>
      cartDialogRef.current
        ?.querySelector<HTMLElement>(focusableSelector)
        ?.focus(),
    );
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", handleKeyDown);
      window.requestAnimationFrame(() => cartTriggerRef.current?.focus());
    };
  }, [cartOpen, closeCart]);

  useEffect(() => {
    if (!menuRestaurant) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuRestaurant(null);
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [menuRestaurant]);

  useEffect(() => {
    let active = true;
    setOrdersLoading(true);
    setOrdersError(null);
    const refresh = async () => {
      try {
        const result = await getOrders();
        const statusEntries = await Promise.allSettled(
          result.map((order) => getOrderStatus(order.order_id)),
        );
        if (!active) return;
        setOrders(
          result.map((order, index) => {
            const status = statusEntries[index];
            if (status.status !== "fulfilled") return order;
            return {
              ...order,
              status: status.value.status,
              lifecycle_status: status.value.lifecycle_status,
              status_history: status.value.status_history,
            };
          }),
        );
      } catch (error: unknown) {
        if (active) setOrdersError(parseApiError(error));
      } finally {
        if (active) setOrdersLoading(false);
      }
    };
    void refresh();
    const interval = window.setInterval(() => void refresh(), 5_000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, []);

  const visibleRestaurants = useMemo(() => {
    const query = search.trim().toLowerCase();
    const filtered = restaurants.filter(
      (restaurant) =>
        (!query ||
          restaurant.name.toLowerCase().includes(query) ||
          restaurant.cuisine.toLowerCase().includes(query)) &&
        (cuisine === "All" || restaurant.cuisine === cuisine),
    );
    return showAll ? filtered : filtered.slice(0, 6);
  }, [restaurants, search, cuisine, showAll]);

  useEffect(() => {
    let active = true;
    setMenuError(null);
    Promise.allSettled(
      visibleRestaurants.map((restaurant) =>
        getMenu(restaurant.id, profile),
      ),
    ).then((results) => {
      if (!active) return;
      const next: Record<string, MenuDish[]> = {};
      const rejected: string[] = [];
      results.forEach((result, index) => {
        if (result.status === "fulfilled") {
          next[visibleRestaurants[index].id] = result.value.dishes;
        } else {
          rejected.push(visibleRestaurants[index].name);
        }
      });
      setMenuCache((current) => ({ ...current, ...next }));
      if (rejected.length) {
        setMenuError(`Menus unavailable for ${rejected.join(", ")}.`);
      }
    });
    return () => {
      active = false;
    };
  }, [visibleRestaurants, profile]);

  const cuisineOptions = useMemo(
    () =>
      Array.from(new Set(restaurants.map((restaurant) => restaurant.cuisine))),
    [restaurants],
  );

  const cityTheme =
    cityThemes[profile.city as CityName] ?? CITY_THEMES.Bengaluru;

  const preview = useMemo(() => parsePreview(toolTrace), [toolTrace]);
  const previewItems = Array.isArray(preview?.items)
    ? (preview.items as Array<Record<string, unknown>>)
    : [];
  const previewHighValue = Boolean(preview?.requires_double_confirmation);

  const cartCount = cart.items.reduce(
    (total, item) => total + item.quantity,
    0,
  );
  const cartEta = (cart as CartState & { eta_minutes?: number }).eta_minutes;
  const merchantCount = new Set(
    cart.items.map((item) => item.restaurant_id),
  ).size;
  const highValue =
    cart.subtotal > 2000 || cart.requires_double_confirmation;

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
      `${(targetRect.top - sourceRect.top) * 0.55 - 72}px`,
    );
    jet.style.left = `${sourceRect.left + sourceRect.width / 2}px`;
    jet.style.top = `${sourceRect.top + sourceRect.height / 2}px`;
    document.body.appendChild(jet);
    jet.addEventListener("animationend", () => jet.remove(), { once: true });
    window.setTimeout(() => jet.remove(), 700);
  }

  async function addDish(
    dishId: string,
    source: HTMLElement,
    item: {
      name: string;
      unit_price: number;
      restaurant_id: string;
    },
  ) {
    if (!sessionId || !dishId || !item.restaurant_id) {
      setCartNotice("This quick-add item is missing its cart identifiers.");
      return;
    }
    const snapshot = cart;
    flyToCart(source);
    const existing = snapshot.items.find((entry) => entry.dish_id === dishId);
    setCart({
      ...snapshot,
      items: existing
        ? snapshot.items.map((entry) =>
            entry.dish_id === dishId
              ? {
                  ...entry,
                  quantity: entry.quantity + 1,
                  line_total: entry.unit_price * (entry.quantity + 1),
                }
              : entry,
          )
        : [
            ...snapshot.items,
            {
              dish_id: dishId,
              restaurant_id: item.restaurant_id,
              name: item.name,
              quantity: 1,
              unit_price: item.unit_price,
              line_total: item.unit_price,
            },
          ],
      subtotal: snapshot.subtotal + item.unit_price,
    });
    setCartNotice(null);
    try {
      const response = await postCartAdd(
        sessionId,
        dishId,
        item.restaurant_id,
        1,
        profile,
      );
      if (response.cart) setCart(response.cart);
      if (response.double_confirmation_token) {
        setDoubleToken(response.double_confirmation_token);
      }
      if (!response.added) {
        setCart(snapshot);
        setCartNotice(
          response.warnings.blocked_reasons?.join(", ") ??
            "This dish was blocked by a safety gate.",
        );
      }
    } catch (error: unknown) {
      const refreshed = await refreshCartAfterNotFound(error);
      if (refreshed) {
        setCart(refreshed);
        setCartNotice("Cart state refreshed from the server.");
        return;
      }
      setCart(snapshot);
      setCartNotice(parseApiError(error));
    }
  }

  async function refreshCartAfterNotFound(
    error: unknown,
  ): Promise<CartState | null> {
    if (!isApiNotFound(error)) return null;
    try {
      return await getCart(sessionId);
    } catch {
      return null;
    }
  }

  async function updateQuantity(item: CartItem, quantity: number) {
    const itemId = getCartItemId(item);
    const restaurantId = getCartItemRestaurantId(item);
    if (!sessionId || !itemId || !restaurantId) {
      setCartNotice("This cart item is missing its cart identifiers.");
      return;
    }
    if (quantity < 1) return;
    try {
      const response = await postCartUpdate(
        sessionId,
        itemId,
        restaurantId,
        quantity,
        profile,
      );
      setCart(response.cart);
    } catch (error: unknown) {
      const refreshed = await refreshCartAfterNotFound(error);
      if (refreshed) {
        setCart(refreshed);
        setCartNotice("Cart state refreshed from the server.");
        return;
      }
      setCartNotice(parseApiError(error));
    }
  }

  async function removeDish(item: CartItem) {
    const itemId = getCartItemId(item);
    const restaurantId = getCartItemRestaurantId(item);
    if (!sessionId || !itemId || !restaurantId) {
      setCartNotice("This cart item is missing its cart identifiers.");
      return;
    }
    try {
      const response = await postCartRemove(
        sessionId,
        itemId,
        restaurantId,
      );
      setCart(response.cart);
    } catch (error: unknown) {
      const refreshed = await refreshCartAfterNotFound(error);
      if (refreshed) {
        setCart(refreshed);
        setCartNotice("Cart state refreshed from the server.");
        return;
      }
      setCartNotice(parseApiError(error));
    }
  }

  async function clearCart() {
    if (!sessionId) {
      setCartNotice("This cart is missing its session identifier.");
      return;
    }
    try {
      const response = await postCartClear(sessionId);
      setCart(response.cart);
      setCartNotice(null);
    } catch (error: unknown) {
      const refreshed = await refreshCartAfterNotFound(error);
      if (refreshed) {
        setCart(refreshed);
        setCartNotice("Cart state refreshed from the server.");
        return;
      }
      setCartNotice(parseApiError(error));
    }
  }

  async function confirmCart() {
    if (!sessionId) {
      setCartNotice("This cart is missing its session identifier.");
      return;
    }
    setCartNotice(null);
    try {
      if (highValue && !doubleStep) {
        const response = await postCartConfirm(sessionId, true, false);
        if (response.status === "needs_double_confirmation") {
          setDoubleStep(true);
          setCartNotice(
            "This high-value order requires a second explicit confirmation.",
          );
          return;
        }
        if (response.status === "placed") {
          setCart(EMPTY_CART);
          closeCart();
          return;
        }
        setCartNotice(response.reason ?? "Order confirmation was refused.");
        return;
      }
      if (highValue && !doubleConfirmed) return;
      const response = await postCartConfirm(
        sessionId,
        true,
        highValue,
        highValue ? doubleToken ?? undefined : undefined,
      );
      if (response.status === "placed") {
        setCart(EMPTY_CART);
        setDoubleToken(null);
        setDoubleStep(false);
        setDoubleConfirmed(false);
        closeCart();
      } else if (response.status === "needs_double_confirmation") {
        setDoubleStep(true);
        setCartNotice(
          "This high-value order requires a second explicit confirmation.",
        );
      } else {
        setCartNotice(response.reason ?? "Order confirmation was refused.");
      }
    } catch (error: unknown) {
      const refreshed = await refreshCartAfterNotFound(error);
      if (refreshed) {
        setCart(refreshed);
        setCartNotice("Cart state refreshed from the server.");
        return;
      }
      setCartNotice(parseApiError(error));
    }
  }

  async function openMenu(restaurant: Restaurant) {
    setMenuRestaurant(restaurant);
    setMenuLoading(true);
    setMenuError(null);
    try {
      const response = await getMenu(restaurant.id, profile);
      setMenuDishes(response.dishes);
      setMenuCache((current) => ({
        ...current,
        [restaurant.id]: response.dishes,
      }));
    } catch (error: unknown) {
      setMenuError(parseApiError(error));
    } finally {
      setMenuLoading(false);
    }
  }

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || chatLoading) return;
    setMessages((current) => [...current, { role: "user", text: trimmed }]);
    setChatDraft("");
    setChatLoading(true);
    setChatError(null);
    setToolTrace([]);
    setChatStages([]);
    let streamReplySeen = false;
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
          setToolTrace((current) => [...current, trace as ToolTrace]);
        },
        (reply) => {
          streamReplySeen = true;
          setMessages((current) => [
            ...current,
            { role: "assistant", text: reply },
          ]);
        },
      );
      setChatResponse(response);
      setCart(response.cart);
      setToolTrace((current) =>
        response.tool_trace?.length ? response.tool_trace : current,
      );
      if (response.double_confirmation_token) {
        setDoubleToken(response.double_confirmation_token);
      }
      if (!streamReplySeen) {
        setMessages((current) => [
          ...current,
          { role: "assistant", text: response.reply },
        ]);
      }
    } catch (streamError: unknown) {
      try {
        const response = await postChat(sessionId, trimmed, profile);
        setChatResponse(response);
        setCart(response.cart);
        setToolTrace(response.tool_trace ?? []);
        setChatStages(["final"]);
        if (response.double_confirmation_token) {
          setDoubleToken(response.double_confirmation_token);
        }
        setMessages((current) => [
          ...current,
          { role: "assistant", text: response.reply },
        ]);
      } catch (fallbackError: unknown) {
        const error =
          fallbackError instanceof Error
            ? fallbackError
            : streamError instanceof Error
              ? streamError
              : new Error("The chat request failed.");
        setChatError(parseApiError(error));
        setMessages((current) => [
          ...current,
          { role: "assistant", text: parseApiError(error) },
        ]);
      }
    } finally {
      setChatLoading(false);
    }
  }

  function submitChat(event: FormEvent) {
    event.preventDefault();
    void sendMessage(chatDraft);
  }

  function confirmPreview() {
    setPreviewConfirmed(false);
    void sendMessage(
      previewHighValue ? "yes, confirm high value" : "yes",
    );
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
    } catch (error: unknown) {
      setOrdersError(parseApiError(error));
    } finally {
      setCanceling(null);
    }
  }

  function logout() {
    clearAuthToken();
    setAuthUser(null);
    setAuthOpen(false);
  }

  return (
    <div className="tg-app">
      <header className="tg-topbar">
        <a className="tg-brand" href="/" aria-label="Twiggy Genie home">
          {/* <span className="tg-brand-mark">
            <Sparkles size={17} aria-hidden="true" />
          </span> */}
          <span>
            <strong>Twiggy Genie</strong>
            <small>Safe flavour, made simple</small>
          </span>
        </a>
        <div className="tg-auth-cluster">
          {authUser ? (
            <div className="tg-user">
              {authUser.avatar_url && !avatarFailed ? (
                <img
                  src={authUser.avatar_url}
                  alt={`${authUser.name} avatar`}
                  onError={() => setAvatarFailed(true)}
                />
              ) : (
                <span aria-label={`${authUser.name} initials`}>
                  {initialsFor(authUser.name)}
                </span>
              )}
              <button
                type="button"
                aria-expanded={authOpen}
                onClick={() => setAuthOpen((current) => !current)}
              >
                <strong>{authUser.name}</strong>
                <small>{authUser.email}</small>
              </button>
            </div>
          ) : (
            <a className="tg-google" href={getGoogleLoginUrl()}>
              Continue with Google
            </a>
          )}
          <button
            ref={cartTriggerRef}
            className="tg-cart-button"
            type="button"
            data-cart-target="true"
            data-cart-count={cartCount}
            aria-label={`Open cart, ${cartCount} ${cartCount === 1 ? "item" : "items"}`}
            aria-expanded={cartOpen}
            aria-controls="tg-cart-modal"
            onClick={() => {
              setAuthOpen(false);
              setCartOpen(true);
            }}
          >
            <ShoppingCart size={19} aria-hidden="true" />
            <span>Cart</span>
            {cartCount > 0 && (
              <b className="tg-cart-badge">{cartCount}</b>
            )}
          </button>
        </div>
        {authOpen && authUser && (
          <div className="tg-profile-popover">
            <div>
              <span>Personal taste</span>
              <strong>{formatLabel(profile.diet)}</strong>
            </div>
            <p>
              {profile.allergens.length
                ? `Avoiding ${profile.allergens.map(formatLabel).join(", ")}`
                : "No allergen exclusions"}
            </p>
            {authError && <p className="tg-inline-error">{authError}</p>}
            <button type="button" onClick={logout}>
              <LogOut size={15} aria-hidden="true" />
              Logout
            </button>
          </div>
        )}
      </header>

      <section
        className={`tg-city-banner${themeTransitioning ? " is-switching" : ""}`}
        aria-label={`${profile.city} discovery banner`}
      >
        <span
          className="tg-gradient-layer tg-gradient-previous"
          style={{ background: previousTheme.heroGradient }}
          aria-hidden="true"
        />
        <span
          className={`tg-gradient-layer tg-gradient-current${themeTransitioning ? " is-transitioning" : ""}`}
          style={{ background: cityTheme.heroGradient }}
          aria-hidden="true"
        />
        <div className="tg-banner-copy">
          <span className="tg-banner-kicker">
            {formatLabel(cityTheme.mood).toUpperCase()} / CITY EDITION
          </span>
          <h1>{profile.city}, on the menu.</h1>
          <p>{cityTheme.tagline}</p>
        </div>
        <nav className="tg-city-switcher" aria-label="Change delivery city">
          {CITY_NAMES.map((city) => (
            <button
              key={city}
              type="button"
              aria-pressed={profile.city === city}
              onClick={() =>
                setProfile((current) => ({
                  ...current,
                  city,
                }))
              }
            >
              {city}
            </button>
          ))}
        </nav>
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
              <h1>Safe favourites, ready now</h1>
              <p>
                Curated for <strong>{formatLabel(profile.diet)}</strong> with
                your allergen guardrails applied.
              </p>
            </div>
            <span className="tg-result-count">
              {restaurants.length} venues
            </span>
          </div>

          <div className="tg-filter-panel">
            <div className="tg-filter-title">
              <SlidersHorizontal size={15} aria-hidden="true" />
              <span>Always-on filters</span>
            </div>
            <label className="tg-search-control">
              <Search size={16} aria-hidden="true" />
              <span className="tg-sr-only">Search</span>
              <input
                type="search"
                value={search}
                placeholder="Search dishes, restaurants or cuisine"
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <label>
              <span>Diet</span>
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
            <label>
              <span>Cuisine</span>
              <select
                value={cuisine}
                onChange={(event) => setCuisine(event.target.value)}
              >
                <option>All</option>
                {cuisineOptions.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </label>
            <label>
              <span>Max price</span>
              <input
                type="number"
                min="0"
                value={maxPrice ?? ""}
                placeholder="₹"
                onChange={(event) =>
                  setMaxPrice(
                    event.target.value === ""
                      ? null
                      : Number(event.target.value),
                  )
                }
              />
            </label>
            <label>
              <span>Max ETA</span>
              <input
                type="number"
                min="0"
                value={maxEta ?? ""}
                placeholder="min"
                onChange={(event) =>
                  setMaxEta(
                    event.target.value === ""
                      ? null
                      : Number(event.target.value),
                  )
                }
              />
            </label>
            <label>
              <span>Rating</span>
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
            </label>
            <label className="tg-open-toggle">
              <input
                type="checkbox"
                checked={openOnly}
                onChange={(event) => setOpenOnly(event.target.checked)}
              />
              <span>Open now</span>
            </label>
            <div className="tg-allergen-filter">
              <span>Exclude allergens</span>
              <div>
                {ALLERGENS.map((allergen) => {
                  const active = profile.allergens.includes(allergen);
                  return (
                    <button
                      key={allergen}
                      type="button"
                      className={active ? "is-active" : ""}
                      aria-pressed={active}
                      onClick={() =>
                        setProfile((current) => ({
                          ...current,
                          allergens: active
                            ? current.allergens.filter(
                                (item) => item !== allergen,
                              )
                            : [...current.allergens, allergen],
                        }))
                      }
                    >
                      {formatLabel(allergen)}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {restaurantError && (
            <p className="tg-inline-error">
              <AlertTriangle size={14} aria-hidden="true" />
              {restaurantError}
            </p>
          )}
          {menuError && (
            <p className="tg-inline-error">
              <AlertTriangle size={14} aria-hidden="true" />
              {menuError}
            </p>
          )}

          {restaurantLoading ? (
            <div className="tg-loading-card">
              <LoaderCircle size={20} aria-hidden="true" />
              Finding safe favourites…
            </div>
          ) : (
            <div className="tg-restaurants">
              {visibleRestaurants.map((restaurant) => {
                const keyDishes = menuCache[restaurant.id]?.slice(0, 2) ?? [];
                return (
                  <article
                    key={restaurant.id}
                    className="tg-restaurant-card"
                    role="button"
                    tabIndex={0}
                    onClick={() => void openMenu(restaurant)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        void openMenu(restaurant);
                      }
                    }}
                  >
                    <div className="tg-card-visual">
                      <span className="tg-card-cuisine">
                        <Utensils size={14} aria-hidden="true" />
                        {restaurant.cuisine}
                      </span>
                      <span
                        className={
                          restaurant.is_open ? "tg-open" : "tg-closed"
                        }
                      >
                        {restaurant.is_open ? "Open now" : "Closed"}
                      </span>
                    </div>
                    <div className="tg-card-body">
                      <div className="tg-card-title">
                        <div>
                          <h2>{restaurant.name}</h2>
                          <p>{restaurant.safe_description}</p>
                        </div>
                        <span className="tg-rating">
                          <Star size={13} fill="currentColor" aria-hidden="true" />
                          {restaurant.rating.toFixed(1)}
                        </span>
                      </div>
                      <div className="tg-card-meta">
                        <span>
                          <Clock size={13} aria-hidden="true" />
                          {restaurant.eta_minutes == null
                            ? "ETA on menu"
                            : `${restaurant.eta_minutes} min`}
                        </span>
                        <span>
                          {"₹".repeat(Math.max(1, restaurant.price_band))}
                        </span>
                        <span>{restaurant.city}</span>
                      </div>
                      <div className="tg-key-dishes">
                        {keyDishes.length ? (
                          keyDishes.map((dish) => (
                            <div key={dish.id}>
                              <span>
                                {dish.name}
                                <small>₹{dish.price}</small>
                              </span>
                              <button
                                type="button"
                                disabled={!restaurant.is_open}
                                onClick={(event) => {
                                  event.stopPropagation();
                                  void addDish(dish.id, event.currentTarget, {
                                    name: dish.name,
                                    unit_price: dish.price,
                                    restaurant_id: dish.restaurant_id,
                                  });
                                }}
                              >
                                <Plus size={14} aria-hidden="true" />
                                Add
                              </button>
                            </div>
                          ))
                        ) : (
                          <span className="tg-menu-loading">
                            <LoaderCircle size={13} aria-hidden="true" />
                            Loading key dishes…
                          </span>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
          {restaurants.length > 6 && (
            <button
              type="button"
              className="tg-show-all"
              onClick={() => setShowAll((current) => !current)}
            >
              {showAll ? "Show fewer" : "Show all restaurants"}
            </button>
          )}
        </section>

        <aside className="tg-genie-pane" aria-label="Twiggy Genie workspace">
          <div className="tg-genie-tabs">
            <button
              type="button"
              aria-current={genieView === "chat" ? "page" : undefined}
              onClick={() => setGenieView("chat")}
            >
              <MessageCircle size={15} aria-hidden="true" />
              Genie Chat
            </button>
            <button
              type="button"
              aria-current={genieView === "orders" ? "page" : undefined}
              onClick={() => setGenieView("orders")}
            >
              <Package size={15} aria-hidden="true" />
              Orders
            </button>
          </div>

          {genieView === "chat" ? (
            <section className="tg-chat">
              <div className="tg-chat-head">
                <div>
                  <span className="tg-kicker">TWIGGY GENIE</span>
                  <h2>Your safe-ordering copilot</h2>
                </div>
                <span className={chatLoading ? "is-working" : ""}>
                  {chatLoading ? "Thinking…" : "Ready"}
                </span>
              </div>
              <div className="tg-messages">
                {messages.length === 0 && (
                  <div className="tg-chat-empty">
                    <Sparkles size={22} aria-hidden="true" />
                    <strong>What are you craving?</strong>
                    <p>
                      Ask for a dish, a safe swap, or a budget-friendly meal.
                    </p>
                  </div>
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
                    <span key={stage}>
                      {stage === "final" && (
                        <Check size={11} aria-hidden="true" />
                      )}
                      {formatLabel(stage)}
                    </span>
                  ))}
                </div>
              )}

              {chatError && (
                <p className="tg-inline-error">
                  <AlertTriangle size={14} aria-hidden="true" />
                  {chatError}
                </p>
              )}

              {(chatResponse?.shielded_injections?.length ?? 0) > 0 && (
                <div className="tg-shielded-banner" role="status">
                  <AlertTriangle size={15} aria-hidden="true" />
                  <div>
                    <strong>Prompt injection shielded</strong>
                    {chatResponse?.shielded_injections?.map((injection) => (
                      <span key={injection.restaurant_id}>
                        {injection.restaurant_name}: {injection.flags.join(", ")}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {(chatResponse?.candidates?.length ?? 0) > 0 && (
                <div className="tg-genie-actions">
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
                          void addDish(candidate.dish_id, event.currentTarget, {
                            name: candidate.name,
                            unit_price: candidate.price,
                            restaurant_id: candidate.restaurant_id,
                          })
                        }
                      >
                        <Plus size={14} aria-hidden="true" />
                        Add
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
                      <span>
                        {swap.name}
                        <small>{swap.restaurant_name}</small>
                      </span>
                      <strong>₹{swap.price}</strong>
                    </button>
                  ))}
                </div>
              )}

              {toolTrace.length > 0 && (
                <details className="tg-tool-trace">
                  <summary>Tool trace ({toolTrace.length})</summary>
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
                      <span>
                        {String(item.quantity)} × {String(item.name)}
                      </span>
                      <strong>
                        ₹{Number(item.line_total).toLocaleString("en-IN")}
                      </strong>
                    </div>
                  ))}
                  <p>
                    Subtotal ₹
                    {Number(preview.subtotal).toLocaleString("en-IN")} ·{" "}
                    {String(preview.eta_minutes)} min
                  </p>
                  {previewHighValue && (
                    <label>
                      <input
                        type="checkbox"
                        checked={previewConfirmed}
                        onChange={(event) =>
                          setPreviewConfirmed(event.target.checked)
                        }
                      />
                      I explicitly confirm this ₹2,000+ order.
                    </label>
                  )}
                  <div>
                    <button
                      type="button"
                      disabled={previewHighValue && !previewConfirmed}
                      onClick={confirmPreview}
                    >
                      Confirm order
                    </button>
                    <button
                      type="button"
                      onClick={() => void sendMessage("cancel")}
                    >
                      Cancel
                    </button>
                  </div>
                </article>
              )}

              <form className="tg-chat-input" onSubmit={submitChat}>
                <input
                  value={chatDraft}
                  onChange={(event) => setChatDraft(event.target.value)}
                  placeholder="Ask Genie for a safe meal…"
                  aria-label="Ask Twiggy Genie"
                />
                <button type="submit" disabled={chatLoading}>
                  {chatLoading ? (
                    <LoaderCircle size={17} aria-hidden="true" />
                  ) : (
                    <Send size={17} aria-hidden="true" />
                  )}
                  <span>Send</span>
                </button>
              </form>
            </section>
          ) : (
            <section className="tg-orders-pane">
              <div className="tg-orders-head">
                <div>
                  <span className="tg-kicker">ORDERS</span>
                  <h2>Live delivery</h2>
                </div>
                <button
                  type="button"
                  onClick={() => setGenieView("chat")}
                >
                  Back to chat
                </button>
              </div>
              {ordersError && (
                <p className="tg-inline-error">
                  <AlertTriangle size={14} aria-hidden="true" />
                  {ordersError}
                </p>
              )}
              {ordersLoading && orders.length === 0 ? (
                <div className="tg-loading-card">
                  <LoaderCircle size={20} aria-hidden="true" />
                  Loading orders…
                </div>
              ) : orders.length === 0 ? (
                <div className="tg-orders-empty">
                  <Package size={24} aria-hidden="true" />
                  <strong>No orders yet</strong>
                  <p>Your confirmed orders will appear here.</p>
                </div>
              ) : (
                <div className="tg-orders">
                  {orders.map((order) => {
                    const activeStep = currentStep(order.status);
                    return (
                      <article key={order.order_id}>
                        <div>
                          <strong>{order.order_id}</strong>
                          <span>
                            ₹{order.subtotal.toLocaleString("en-IN")}
                          </span>
                        </div>
                        <p>{formatLabel(order.status)}</p>
                        <div className="tg-order-steps">
                          {ORDER_STEPS.map((step, index) => (
                            <span
                              key={step}
                              className={index <= activeStep ? "is-active" : ""}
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
                            {canceling === order.order_id
                              ? "Canceling…"
                              : "Cancel order"}
                          </button>
                        )}
                      </article>
                    );
                  })}
                </div>
              )}
            </section>
          )}
        </aside>
      </main>

      {cartOpen && (
        <div
          className={`tg-cart-backdrop${cartClosing ? " is-closing" : ""}`}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeCart();
          }}
        >
          <section
            ref={cartDialogRef}
            className="tg-cart-modal"
            id="tg-cart-modal"
            role="dialog"
            aria-modal="true"
            aria-label="Cart"
            aria-describedby="tg-cart-description"
          >
            <div className="tg-cart-modal-head">
              <div>
                <span className="tg-kicker">LIVE CART</span>
                <h2>
                  {cartCount} {cartCount === 1 ? "item" : "items"}
                </h2>
              </div>
              <button type="button" onClick={closeCart}>
                <X size={18} aria-hidden="true" />
                <span className="tg-sr-only">Close cart</span>
              </button>
            </div>
            <p id="tg-cart-description" className="tg-cart-description">
              Review quantities, merchant details and confirmation.
            </p>
            {cartNotice && (
              <p className="tg-cart-notice">
                <AlertTriangle size={14} aria-hidden="true" />
                {cartNotice}
              </p>
            )}
            {merchantCount > 1 && (
              <p className="tg-split-warning">
                <AlertTriangle size={14} aria-hidden="true" />
                This cart includes multiple merchants. Delivery estimates may be
                split.
              </p>
            )}
            {cartLoading ? (
              <div className="tg-loading-card">
                <LoaderCircle size={20} aria-hidden="true" />
                Loading cart…
              </div>
            ) : cart.items.length === 0 ? (
              <div className="tg-cart-empty">
                <ShoppingCart size={26} aria-hidden="true" />
                <strong>Your cart is empty</strong>
                <p>Add a safe favourite to get started.</p>
              </div>
            ) : (
              <>
                <div className="tg-cart-items">
                  {cart.items.map((item) => (
                    <article key={getCartItemId(item) ?? "missing-item-id"}>
                      <div>
                        <strong>{item.name}</strong>
                        <span>
                          ₹{item.unit_price.toLocaleString("en-IN")} each
                        </span>
                      </div>
                      <div className="tg-cart-quantity">
                        <button
                          type="button"
                          onClick={() =>
                            void updateQuantity(
                              item,
                              item.quantity - 1,
                            )
                          }
                        >
                          <Minus size={14} aria-hidden="true" />
                          <span className="tg-sr-only">Decrease quantity</span>
                        </button>
                        <strong>{item.quantity}</strong>
                        <button
                          type="button"
                          onClick={() =>
                            void updateQuantity(
                              item,
                              item.quantity + 1,
                            )
                          }
                        >
                          <Plus size={14} aria-hidden="true" />
                          <span className="tg-sr-only">Increase quantity</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void removeDish(item)}
                        >
                          <Trash2 size={14} aria-hidden="true" />
                          <span className="tg-sr-only">Remove item</span>
                        </button>
                      </div>
                      <strong>
                        ₹{item.line_total.toLocaleString("en-IN")}
                      </strong>
                    </article>
                  ))}
                </div>
                <div className="tg-cart-summary">
                  <div>
                    <span>Subtotal</span>
                    <strong>
                      ₹{cart.subtotal.toLocaleString("en-IN")}
                    </strong>
                  </div>
                  <span>
                    <Clock size={14} aria-hidden="true" />
                    {cartEta
                      ? `Estimated ETA ${cartEta} min`
                      : "ETA confirmed at checkout"}
                  </span>
                  <button type="button" onClick={() => void clearCart()}>
                    Clear cart
                  </button>
                </div>
                {highValue && doubleStep && (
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
                  disabled={highValue && doubleStep && !doubleConfirmed}
                  onClick={() => void confirmCart()}
                >
                  {highValue && doubleStep
                    ? "Confirm high-value order"
                    : "Confirm order"}
                </button>
              </>
            )}
          </section>
        </div>
      )}

      {menuRestaurant && (
        <div
          className="tg-menu-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setMenuRestaurant(null);
          }}
        >
          <section
            className="tg-menu-modal"
            role="dialog"
            aria-modal="true"
            aria-label={`${menuRestaurant.name} menu`}
          >
            <header>
              <div>
                <span className="tg-kicker">{menuRestaurant.cuisine}</span>
                <h2>{menuRestaurant.name}</h2>
                <p>
                  {menuRestaurant.safe_description} ·{" "}
                  {menuRestaurant.is_open ? "Open now" : "Closed"}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setMenuRestaurant(null)}
              >
                <X size={18} aria-hidden="true" />
                <span className="tg-sr-only">Close menu</span>
              </button>
            </header>
            {menuError && (
              <p className="tg-inline-error">
                <AlertTriangle size={14} aria-hidden="true" />
                {menuError}
              </p>
            )}
            {menuLoading ? (
              <div className="tg-loading-card">
                <LoaderCircle size={20} aria-hidden="true" />
                Loading the full menu…
              </div>
            ) : (
              <div className="tg-menu-dishes">
                {menuDishes.map((dish) => (
                  <article key={dish.id}>
                    <div>
                      <div>
                        <strong>{dish.name}</strong>
                        <span>
                          {formatLabel(dish.veg_type)} ·{" "}
                          {dish.jain_friendly ? "Jain friendly" : "Standard"}
                        </span>
                      </div>
                      <span className="tg-dish-rating">
                        <Star size={12} fill="currentColor" aria-hidden="true" />
                        {dish.rating.toFixed(1)}
                      </span>
                    </div>
                    <p>
                      ₹{dish.price} · {dish.prep_minutes} min prep
                      {dish.allergens.length
                        ? ` · Avoid ${dish.allergens
                            .map(formatLabel)
                            .join(", ")}`
                        : ""}
                    </p>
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
                      <Plus size={14} aria-hidden="true" />
                      {menuRestaurant.is_open ? "Add" : "Restaurant closed"}
                    </button>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
