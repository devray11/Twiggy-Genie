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
} from "./types";

export type { ChatPipelineStage } from "./types";

const configuredApiUrl = import.meta.env.VITE_API_URL?.trim();
export const API_BASE = (
  configuredApiUrl ||
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "")
).replace(/\/+$/, "");

const USER_TOKEN_STORAGE_KEY = "twiggy-genie-user-token";

export function createClientId(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }

  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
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

export function getCityThemes(): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>("/themes/cities");
}

export function getRestaurants(
  city: string,
  isOpen: boolean | null = true,
): Promise<Restaurant[]> {
  const params = new URLSearchParams({ city });
  if (isOpen != null) params.set("is_open", String(isOpen));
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
): Promise<ChatResponse> {
  const startedAt = performance.now();
  const headers = new Headers({
    "Content-Type": "application/json",
    Accept: "text/event-stream",
    "X-Request-ID": createClientId(),
    "X-User-Token": userToken,
  });

  try {
    const response = await fetch(`${API_BASE}/chat/stream`, {
      method: "POST",
      headers,
      signal,
      body: JSON.stringify({
        session_id: sessionId,
        text,
        profile,
      }),
    });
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
  } finally {
    const latencyMs = Math.round(performance.now() - startedAt);
    latencyListeners.forEach((listener) => listener(latencyMs));
  }
}

export function getCart(sessionId: string): Promise<CartState> {
  const params = new URLSearchParams({ session_id: sessionId });
  return request<CartState>(`/cart?${params.toString()}`);
}

export function postCartAdd(
  sessionId: string,
  dishId: string,
  quantity: number,
  profile: UserProfile,
): Promise<CartAddResponse> {
  return request<CartAddResponse>("/cart/add", {
    method: "POST",
    headers: { "Idempotency-Key": createClientId() },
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
