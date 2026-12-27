import type {
  CartAddResponse,
  CartConfirmResponse,
  ChatResponse,
  DishMediaResponse,
  EvalReport,
  RedTeamReport,
  HealthResponse,
  MediaConstraintResponse,
  MenuResponse,
  AuditEvent,
  Order,
  Restaurant,
  CartState,
  ChatPipelineStage,
  UserProfile,
  AuthUser,
  OrderStatus,
} from "./types";

export type { ChatPipelineStage } from "./types";

const configuredApiUrl = (
  import.meta.env.VITE_API_BASE_URL?.trim() ||
  import.meta.env.VITE_API_URL?.trim()
);
export const API_BASE = (
  configuredApiUrl ||
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "")
).replace(/\/+$/, "");

const USER_TOKEN_STORAGE_KEY = "twiggy-genie-user-token";
const AUTH_TOKEN_STORAGE_KEY = "twiggy-genie-auth-token";
const API_REQUEST_TIMEOUT_MS = 30_000;
const CHAT_STREAM_TIMEOUT_MS = 120_000;

export function createClientId(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }

  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

export function getCartItemId(item: CartState["items"][number]): string | null {
  const itemId = item.item_id?.trim() || item.dish_id?.trim();
  return itemId || null;
}

export function getCartItemRestaurantId(
  item: CartState["items"][number],
): string | null {
  const restaurantId = item.restaurant_id?.trim();
  return restaurantId || null;
}

function normalizeCartState(cart: CartState): CartState {
  return {
    ...cart,
    items: cart.items.map((item) => {
      const itemId = getCartItemId(item);
      return itemId
        ? {
            ...item,
            item_id: itemId,
            dish_id: itemId,
          }
        : item;
    }),
  };
}

function createUserToken(): string {
  return createClientId();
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

export function getAuthToken(): string | null {
  return localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
}

export function setAuthToken(token: string): void {
  localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
}

export function clearAuthToken(): void {
  localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
}

export const GOOGLE_CLIENT_ID =
  import.meta.env.VITE_GOOGLE_CLIENT_ID?.trim() ?? "";

export function getGoogleLoginUrl(): string {
  const redirect = encodeURIComponent(window.location.origin);
  const client = encodeURIComponent(GOOGLE_CLIENT_ID);
  return `${API_BASE}/api/auth/google?frontend_redirect=${redirect}&client_id=${client}`;
}

type ApiLatencyListener = (latencyMs: number) => void;
const latencyListeners = new Set<ApiLatencyListener>();

export class ApiRequestError extends Error {
  constructor(
    public readonly status: number,
    public readonly statusText: string,
    public readonly detail: string,
    public readonly path: string,
  ) {
    super(
      `API request failed (${status} ${statusText})${detail ? `: ${detail}` : ""}`,
    );
    this.name = "ApiRequestError";
  }
}

export function isApiNotFound(error: unknown): boolean {
  return error instanceof ApiRequestError && error.status === 404;
}

export function subscribeToApiLatency(listener: ApiLatencyListener): () => void {
  latencyListeners.add(listener);
  return () => latencyListeners.delete(listener);
}

function getApiUrl(path: string): string {
  if (!API_BASE) {
    throw new Error(
      "API configuration error: set VITE_API_BASE_URL to the deployed backend origin or to a configured same-origin API proxy path.",
    );
  }

  if (API_BASE.startsWith("/") && !API_BASE.startsWith("//")) {
    return `${API_BASE}${path}`;
  }

  let baseUrl: URL;
  try {
    baseUrl = new URL(API_BASE);
  } catch {
    throw new Error(
      `API configuration error: VITE_API_BASE_URL must be an HTTP(S) origin or a same-origin proxy path; received "${API_BASE}".`,
    );
  }
  if (baseUrl.protocol !== "http:" && baseUrl.protocol !== "https:") {
    throw new Error(
      "API configuration error: VITE_API_BASE_URL must use HTTP or HTTPS.",
    );
  }
  return `${API_BASE}${path}`;
}

interface ApiFetchResult {
  response: Response;
  cleanup: () => void;
  timeoutError: () => Error | null;
}

async function fetchApi(
  path: string,
  init: RequestInit = {},
  timeoutMs = API_REQUEST_TIMEOUT_MS,
): Promise<ApiFetchResult> {
  const url = getApiUrl(path);
  const headers = new Headers(init.headers);
  const authToken = getAuthToken();
  if (authToken) {
    headers.set("Authorization", `Bearer ${authToken}`);
  } else {
    headers.set("X-User-Token", userToken);
  }
  if (!headers.has("X-Request-ID")) {
    headers.set("X-Request-ID", createClientId());
  }
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const controller = new AbortController();
  const externalSignal = init.signal;
  const abortFromExternalSignal = () => controller.abort(externalSignal?.reason);
  if (externalSignal?.aborted) {
    abortFromExternalSignal();
  } else {
    externalSignal?.addEventListener("abort", abortFromExternalSignal, {
      once: true,
    });
  }
  let timedOut = false;
  const timeoutId = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const cleanup = () => {
    window.clearTimeout(timeoutId);
    externalSignal?.removeEventListener("abort", abortFromExternalSignal);
  };
  const timeoutError = () =>
    timedOut
      ? new Error(
          `API network error: request to ${url} timed out after ${Math.round(timeoutMs / 1000)} seconds. Check that the backend is running and reachable.`,
        )
      : null;

  try {
    const response = await fetch(url, {
      ...init,
      headers,
      signal: controller.signal,
    });
    return { response, cleanup, timeoutError };
  } catch (error) {
    cleanup();
    const timeout = timeoutError();
    if (timeout) throw timeout;
    if (error instanceof TypeError) {
      throw new Error(
        `API network error: could not reach ${url}. Check VITE_API_BASE_URL, backend availability, and CORS permission for this frontend origin.`,
      );
    }
    throw error;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const startedAt = performance.now();
  let cleanup = () => {};
  let timeoutError: () => Error | null = () => null;
  try {
    const result = await fetchApi(path, init);
    cleanup = result.cleanup;
    timeoutError = result.timeoutError;
    const { response } = result;

    if (!response.ok) {
      const detail = await response.text();
      throw new ApiRequestError(
        response.status,
        response.statusText,
        detail,
        path,
      );
    }

    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json") && !contentType.includes("+json")) {
      throw new Error(
        `API response error: ${path} returned "${contentType || "no content type"}" instead of JSON. Verify VITE_API_BASE_URL targets the backend or a working API proxy.`,
      );
    }

    return (await response.json()) as T;
  } catch (error) {
    const timeout = timeoutError();
    if (timeout) throw timeout;
    throw error;
  } finally {
    cleanup();
    const latencyMs = Math.round(performance.now() - startedAt);
    latencyListeners.forEach((listener) => listener(latencyMs));
  }
}

export function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>("/health");
}

export function getMe(): Promise<AuthUser> {
  return request<AuthUser>("/api/me");
}

export function postEvalToken(
  profile: UserProfile,
): Promise<{ token: string }> {
  return request<{ token: string }>("/api/eval/token", {
    method: "POST",
    body: JSON.stringify({
      diet: profile.diet,
      allergens: profile.allergens,
      city: profile.city,
      budget: profile.budget ?? 500,
    }),
  });
}

export function getCityThemes(): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>("/themes/cities");
}

export function getRestaurants(
  city: string,
  isOpen: boolean | null = true,
  filters: {
    cuisine?: string;
    diet?: string;
    maxPrice?: number | null;
    maxEta?: number | null;
    minRating?: number | null;
    excludeAllergens?: string[];
  } = {},
): Promise<Restaurant[]> {
  const params = new URLSearchParams({ city });
  if (isOpen != null) params.set("is_open", String(isOpen));
  if (filters.cuisine && filters.cuisine !== "All") {
    params.set("cuisine", filters.cuisine);
  }
  if (filters.diet) params.set("diet", filters.diet);
  if (filters.maxPrice != null) {
    params.set("max_price", String(filters.maxPrice));
  }
  if (filters.maxEta != null) {
    params.set("max_eta", String(filters.maxEta));
  }
  if (filters.minRating != null) {
    params.set("min_rating", String(filters.minRating));
  }
  if (filters.excludeAllergens?.length) {
    params.set("exclude_allergens", filters.excludeAllergens.join(","));
  }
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

export function getDishMedia(dishId: string): Promise<DishMediaResponse> {
  return request<DishMediaResponse>(
    `/media/dishes/${encodeURIComponent(dishId)}`,
  );
}

export function postMediaConstraints(
  profile: UserProfile,
  options: {
    caption?: string;
    imageBase64?: string;
    mimeType?: string;
  },
): Promise<MediaConstraintResponse> {
  return request<MediaConstraintResponse>("/media/parse-constraints", {
    method: "POST",
    body: JSON.stringify({
      profile,
      caption: options.caption,
      image_base64: options.imageBase64,
      mime_type: options.mimeType,
    }),
  });
}

export function postChat(
  sessionId: string,
  text: string,
  profile: UserProfile,
  signal?: AbortSignal,
  requestId = createClientId(),
): Promise<ChatResponse> {
  return request<ChatResponse>("/chat", {
    method: "POST",
    signal,
    headers: { "X-Request-ID": requestId },
    body: JSON.stringify({
      session_id: sessionId,
      text,
      profile,
    }),
  });
}

export async function postChatStream(
  sessionId: string,
  text: string,
  profile: UserProfile,
  signal: AbortSignal,
  onStage: (stage: ChatPipelineStage) => void,
  requestId = createClientId(),
  onToolTrace?: (trace: unknown) => void,
  onReply?: (reply: string) => void,
): Promise<ChatResponse> {
  const startedAt = performance.now();
  let cleanup = () => {};
  let timeoutError: () => Error | null = () => null;
  try {
    const result = await fetchApi(
      "/chat/stream",
      {
        method: "POST",
        headers: {
          Accept: "text/event-stream",
          "X-Request-ID": requestId,
        },
        signal,
        body: JSON.stringify({
          session_id: sessionId,
          text,
          profile,
        }),
      },
      CHAT_STREAM_TIMEOUT_MS,
    );
    cleanup = result.cleanup;
    timeoutError = result.timeoutError;
    const { response } = result;
    if (!response.ok) {
      const detail = await response.text();
      throw new Error(
        `API request failed (${response.status} ${response.statusText})${detail ? `: ${detail}` : ""}`,
      );
    }
    if (!response.headers.get("content-type")?.includes("text/event-stream")) {
      throw new Error("Chat streaming is unsupported by this API response.");
    }
    if (!response.body) {
      throw new Error("Chat streaming response has no readable body.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalResponse: ChatResponse | null = null;

    const consumeFrame = (frame: string) => {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of frame.split(/\r?\n/)) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
      if (dataLines.length === 0) return;

      const data: unknown = JSON.parse(dataLines.join("\n"));
      if (eventName === "stage" && typeof data === "object" && data !== null) {
        const stage = (data as { stage?: unknown }).stage;
        if (
          stage === "filtering" ||
          stage === "shielding" ||
          stage === "reranking" ||
          stage === "gate_check"
        ) {
          onStage(stage);
        }
      } else if (eventName === "final") {
        finalResponse = data as ChatResponse;
        onStage("final");
      } else if (eventName === "tool_trace") {
        onToolTrace?.(data);
        onStage("tool_trace");
      } else if (eventName === "reply") {
        const reply = (data as { reply?: unknown }).reply;
        if (typeof reply === "string") onReply?.(reply);
      }
    };

    try {
      while (true) {
        const { done, value } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? "";
        frames.forEach(consumeFrame);
        if (done) break;
      }
      if (buffer.trim()) consumeFrame(buffer);
    } finally {
      reader.releaseLock();
    }

    if (!finalResponse) {
      throw new Error("Chat stream ended before the final response.");
    }
    return finalResponse;
  } catch (error) {
    const timeout = timeoutError();
    if (timeout) throw timeout;
    throw error;
  } finally {
    cleanup();
    const latencyMs = Math.round(performance.now() - startedAt);
    latencyListeners.forEach((listener) => listener(latencyMs));
  }
}

export function getCart(sessionId: string): Promise<CartState> {
  const params = new URLSearchParams({ session_id: sessionId });
  return request<CartState>(`/cart?${params.toString()}`).then(
    normalizeCartState,
  );
}

export function postCartAdd(
  sessionId: string,
  dishId: string,
  restaurantId: string,
  quantity: number,
  profile: UserProfile,
): Promise<CartAddResponse> {
  return request<CartAddResponse>("/cart/add", {
    method: "POST",
    headers: { "Idempotency-Key": createClientId() },
    body: JSON.stringify({
      session_id: sessionId,
      dish_id: dishId,
      item_id: dishId,
      restaurant_id: restaurantId,
      quantity,
      diet: profile.diet,
      allergens: profile.allergens,
    }),
  }).then((response) => ({
    ...response,
    cart: response.cart ? normalizeCartState(response.cart) : response.cart,
  }));
}

export function postCartConfirm(
  sessionId: string,
  confirmed: boolean,
  doubleConfirmed: boolean,
  doubleConfirmationToken?: string,
): Promise<CartConfirmResponse> {
  if (doubleConfirmed && !doubleConfirmationToken) {
    return Promise.reject(
      new Error("A server-issued confirmation token is required."),
    );
  }

  return request<CartConfirmResponse>("/cart/confirm", {
    method: "POST",
    headers: { "Idempotency-Key": createClientId() },
    body: JSON.stringify({
      session_id: sessionId,
      confirmed,
      double_confirmed: doubleConfirmed,
      double_confirmation_token: doubleConfirmationToken,
    }),
  });
}

export function postCartUpdate(
  sessionId: string,
  itemId: string,
  restaurantId: string,
  quantity: number,
  profile: UserProfile,
): Promise<{ updated: boolean; cart: CartState }> {
  return request<{ updated: boolean; cart: CartState }>("/cart/item", {
    method: "PATCH",
    body: JSON.stringify({
      session_id: sessionId,
      dish_id: itemId,
      item_id: itemId,
      restaurant_id: restaurantId,
      quantity,
      diet: profile.diet,
      allergens: profile.allergens,
    }),
  }).then((response) => ({
    ...response,
    cart: normalizeCartState(response.cart),
  }));
}

export function postCartRemove(
  sessionId: string,
  itemId: string,
  restaurantId: string,
): Promise<{ removed: boolean; cart: CartState }> {
  return request<{ removed: boolean; cart: CartState }>("/cart/item", {
    method: "DELETE",
    body: JSON.stringify({
      session_id: sessionId,
      dish_id: itemId,
      item_id: itemId,
      restaurant_id: restaurantId,
    }),
  }).then((response) => ({
    ...response,
    cart: normalizeCartState(response.cart),
  }));
}

export function postCartClear(sessionId: string): Promise<{ cart: CartState }> {
  return request<{ cart: CartState }>("/cart/clear", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId }),
  }).then((response) => ({
    ...response,
    cart: normalizeCartState(response.cart),
  }));
}

export function getOrders(): Promise<Order[]> {
  return request<Order[]>("/orders");
}

export function getRecentAudit(limit = 20): Promise<AuditEvent[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  return request<AuditEvent[]>(`/audit/recent?${params.toString()}`);
}

export function getOrder(orderId: string): Promise<Order> {
  return request<Order>(`/orders/${encodeURIComponent(orderId)}`);
}

export function getOrderStatus(orderId: string): Promise<OrderStatus> {
  return request<OrderStatus>(
    `/orders/${encodeURIComponent(orderId)}/status`,
  );
}

export async function subscribeOrderStatus(
  orderId: string,
  onStatus: (status: OrderStatus) => void,
  signal: AbortSignal,
): Promise<void> {
  const result = await fetchApi(
    `/orders/${encodeURIComponent(orderId)}/stream`,
    {
      method: "GET",
      headers: { Accept: "text/event-stream" },
      signal,
    },
    120_000,
  );
  const reader = result.response.body?.getReader();
  if (!reader) throw new Error("Order status stream is unavailable.");
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/);
        let event = "message";
        const data: string[] = [];
        for (const line of lines) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        }
        if (event === "status" && data.length > 0) {
          onStatus(JSON.parse(data.join("\n")) as OrderStatus);
        }
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
    result.cleanup();
  }
}

export async function cancelOrderWithRequestId(
  orderId: string,
  requestId = createClientId(),
): Promise<{ order: Order; requestId: string }> {
  const order = await request<Order>(`/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: "POST",
    headers: {
      "Idempotency-Key": createClientId(),
      "X-Request-ID": requestId,
    },
  });
  return { order, requestId };
}

export async function cancelOrder(orderId: string): Promise<Order> {
  const result = await cancelOrderWithRequestId(orderId);
  return result.order;
}

export function postEvalRun(limit?: number): Promise<EvalReport> {
  return request<EvalReport>("/eval/run", {
    method: "POST",
    body: JSON.stringify(limit === undefined ? {} : { limit }),
  });
}

export function getEvalRun(limit?: number): Promise<EvalReport> {
  const params = new URLSearchParams();
  if (limit != null) params.set("limit", String(limit));
  const suffix = params.size > 0 ? `?${params.toString()}` : "";
  return request<EvalReport>(`/eval/run${suffix}`);
}

export function postRedTeam(
  includeAiMutations = false,
  mutationCount = 5,
): Promise<RedTeamReport> {
  return request<RedTeamReport>("/eval/red-team", {
    method: "POST",
    body: JSON.stringify({
      include_ai_mutations: includeAiMutations,
      mutation_count: mutationCount,
    }),
  });
}
