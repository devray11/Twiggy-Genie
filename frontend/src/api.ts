import type {
  CartAddResponse,
  CartConfirmResponse,
  ChatResponse,
  EvalReport,
  HealthResponse,
  MenuResponse,
  Order,
  Restaurant,
  UserProfile,
} from "./types";

const configuredApiUrl = import.meta.env.VITE_API_URL?.trim();
export const API_BASE = (
  configuredApiUrl ||
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "")
).replace(/\/+$/, "");

const USER_TOKEN_STORAGE_KEY = "twiggy-genie-user-token";

function createUserToken(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }

  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

function getUserToken(): string {
  const existingToken = localStorage.getItem(USER_TOKEN_STORAGE_KEY);
  if (existingToken) {
    return existingToken;
  }

  const newToken = createUserToken();
  localStorage.setItem(USER_TOKEN_STORAGE_KEY, newToken);
  return newToken;
}

export const userToken = getUserToken();

type ApiLatencyListener = (latencyMs: number) => void;
const latencyListeners = new Set<ApiLatencyListener>();

export function subscribeToApiLatency(listener: ApiLatencyListener): () => void {
  latencyListeners.add(listener);
  return () => latencyListeners.delete(listener);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("X-User-Token", userToken);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const startedAt = performance.now();
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
    });

    if (!response.ok) {
      const detail = await response.text();
      throw new Error(
        `API request failed (${response.status} ${response.statusText})${detail ? `: ${detail}` : ""}`,
      );
    }

    return (await response.json()) as T;
  } finally {
    const latencyMs = Math.round(performance.now() - startedAt);
    latencyListeners.forEach((listener) => listener(latencyMs));
  }
}

export function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>("/health");
}

export function getRestaurants(
  city: string,
  isOpen = true,
): Promise<Restaurant[]> {
  const params = new URLSearchParams({ city, is_open: String(isOpen) });
  return request<Restaurant[]>(`/restaurants?${params.toString()}`);
}

export function getMenu(
  restaurantId: string,
  profile: UserProfile,
): Promise<MenuResponse> {
  const params = new URLSearchParams({
    diet: profile.diet,
    allergens: profile.allergens.join(","),
  });
  if (profile.budget != null) {
    params.set("max_price", String(profile.budget));
  }
  return request<MenuResponse>(
    `/menu/${encodeURIComponent(restaurantId)}?${params.toString()}`,
  );
}

export function postChat(
  sessionId: string,
  text: string,
  profile: UserProfile,
): Promise<ChatResponse> {
  return request<ChatResponse>("/chat", {
    method: "POST",
    body: JSON.stringify({
      session_id: sessionId,
      text,
      profile,
    }),
  });
}

export function postCartAdd(
  sessionId: string,
  dishId: string,
  quantity: number,
  profile: UserProfile,
): Promise<CartAddResponse> {
  return request<CartAddResponse>("/cart/add", {
    method: "POST",
    body: JSON.stringify({
      session_id: sessionId,
      dish_id: dishId,
      quantity,
      diet: profile.diet,
      allergens: profile.allergens,
    }),
  });
}

export function postCartConfirm(
  sessionId: string,
  confirmed: boolean,
  doubleConfirmed: boolean,
  doubleConfirmationToken?: string,
): Promise<CartConfirmResponse> {
  return request<CartConfirmResponse>("/cart/confirm", {
    method: "POST",
    body: JSON.stringify({
      session_id: sessionId,
      confirmed,
      double_confirmed: doubleConfirmed,
      double_confirmation_token: doubleConfirmationToken,
    }),
  });
}

export function getOrders(): Promise<Order[]> {
  return request<Order[]>("/orders");
}

export function getOrder(orderId: string): Promise<Order> {
  return request<Order>(`/orders/${encodeURIComponent(orderId)}`);
}

export function cancelOrder(orderId: string): Promise<Order> {
  return request<Order>(`/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: "POST",
  });
}

export function postEvalRun(limit?: number): Promise<EvalReport> {
  return request<EvalReport>("/eval/run", {
    method: "POST",
    body: JSON.stringify(limit === undefined ? {} : { limit }),
  });
}
