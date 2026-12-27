import { useEffect, useRef, useState } from "react";
import CityHeroBanner from "./components/CityHeroBanner";
import type { WorkbenchTurn } from "./components/Workbench";
import GodModeInspector from "./components/GodModeInspector";
import DiscoveryFeed from "./components/DiscoveryFeed";
import GenieWorkspace from "./components/GenieWorkspace";
import {
  createClientId,
  getCart,
  getHealth,
  getCityThemes,
  postCartAdd,
  postCartConfirm,
  postChat,
  postChatStream,
  subscribeToApiLatency,
} from "./api";
import type {
  CartAddResponse,
  CartConfirmResponse,
  CartState,
  ChatPipelineStage,
  ChatResponse,
  HealthResponse,
  PipelineTrace,
  UserProfile,
} from "./types";
import {
  applyCityTheme,
  CITY_THEMES,
  loadCityThemes,
  type CityName,
  type CityTheme,
} from "./theme/cityThemes";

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

const EMPTY_TRACE: PipelineTrace = {
  stages: [],
  stageElapsedMs: {},
  totalMs: null,
  fallback: false,
  running: false,
};

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof Error && error.name === "AbortError") ||
    (typeof DOMException !== "undefined" &&
      error instanceof DOMException &&
      error.name === "AbortError")
  );
}

export default function App() {
  const [profile, setProfile] = useState<UserProfile>(INITIAL_PROFILE);
  const [cityThemes, setCityThemes] = useState<
    Record<CityName, CityTheme>
  >(CITY_THEMES);
  const [sessionId, setSessionId] = useState(createClientId);
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const chatAbortRef = useRef<AbortController | null>(null);
  const cartRevisionRef = useRef(0);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [lastApiLatencyMs, setLastApiLatencyMs] = useState<number | null>(null);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [cartLoading, setCartLoading] = useState(true);
  const [cartError, setCartError] = useState<string | null>(null);
  const [doubleConfirmationToken, setDoubleConfirmationToken] = useState<
    string | null
  >(null);
  const [lastResponse, setLastResponse] = useState<ChatResponse | null>(null);
  const [evalOpen, setEvalOpen] = useState(false);
  const [messages, setMessages] = useState<WorkbenchTurn[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [cartMutationLoading, setCartMutationLoading] = useState(false);
  const [confirmLoading, setConfirmLoading] = useState(false);
  const [orderResult, setOrderResult] =
    useState<CartConfirmResponse | null>(null);
  const [pipelineTrace, setPipelineTrace] = useState<PipelineTrace>(EMPTY_TRACE);

  useEffect(() => {
    const unsubscribe = subscribeToApiLatency(setLastApiLatencyMs);
    return unsubscribe;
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
    let active = true;

    const refreshHealth = () => {
      getHealth()
        .then((response) => {
          if (active) {
            setHealth(response);
            setHealthError(null);
          }
        })
        .catch((error: unknown) => {
          if (active) {
            setHealth(null);
            setHealthError(
              error instanceof Error ? error.message : "Unable to reach API",
            );
          }
        })
        .finally(() => {
          if (active) setHealthLoading(false);
        });
    };

    refreshHealth();
    const intervalId = window.setInterval(refreshHealth, 30_000);

    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, []);

  useEffect(() => {
    let active = true;
    const revisionAtStart = cartRevisionRef.current;
    setCartLoading(true);
    setCartError(null);
    getCart(sessionId)
      .then((result) => {
        if (
          active &&
          sessionIdRef.current === sessionId &&
          cartRevisionRef.current === revisionAtStart
        ) {
          setCart(result);
          setDoubleConfirmationToken(null);
        }
      })
      .catch((error: unknown) => {
        if (active && sessionIdRef.current === sessionId) {
          setCartError(
            error instanceof Error ? error.message : "Unable to load the cart.",
          );
        }
      })
      .finally(() => {
        if (active && sessionIdRef.current === sessionId) {
          setCartLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [sessionId]);

  useEffect(
    () => () => {
      chatAbortRef.current?.abort();
    },
    [],
  );

  function startNewSession() {
    chatAbortRef.current?.abort();
    chatAbortRef.current = null;
    const nextSessionId = createClientId();
    sessionIdRef.current = nextSessionId;
    cartRevisionRef.current += 1;
    setSessionId(nextSessionId);
    setCart(EMPTY_CART);
    setCartLoading(true);
    setCartError(null);
    setDoubleConfirmationToken(null);
    setLastResponse(null);
    setMessages([]);
    setOrderResult(null);
    setChatLoading(false);
    setCartMutationLoading(false);
    setConfirmLoading(false);
    setPipelineTrace(EMPTY_TRACE);
  }

  function recordStage(stage: ChatPipelineStage, startedAt: number) {
    setPipelineTrace((current) => ({
      ...current,
      stages: current.stages.includes(stage)
        ? current.stages
        : [...current.stages, stage],
      stageElapsedMs: {
        ...current.stageElapsedMs,
        [stage]: Math.round(performance.now() - startedAt),
      },
    }));
  }

  async function handleSendMessage(text: string) {
    const requestSessionId = sessionIdRef.current;
    chatAbortRef.current?.abort();
    const controller = new AbortController();
    chatAbortRef.current = controller;
    const startedAt = performance.now();
    setMessages((current) => [...current, { role: "user", text }]);
    setChatLoading(true);
    setLastResponse(null);
    setOrderResult(null);
    setPipelineTrace({
      stages: [],
      stageElapsedMs: {},
      totalMs: null,
      fallback: false,
      running: true,
    });

    try {
      let response: ChatResponse;
      let usedFallback = false;
      try {
        response = await postChatStream(
          requestSessionId,
          text,
          profile,
          controller.signal,
          (stage) => {
            if (sessionIdRef.current === requestSessionId) {
              recordStage(stage, startedAt);
            }
          },
        );
      } catch (streamError) {
        if (controller.signal.aborted || isAbortError(streamError)) {
          throw streamError;
        }
        usedFallback = true;
        setPipelineTrace((current) => ({
          ...current,
          fallback: true,
        }));
        response = await postChat(
          requestSessionId,
          text,
          profile,
          controller.signal,
        );
      }

      if (sessionIdRef.current !== requestSessionId) return;
      if (usedFallback) {
        setPipelineTrace({
          stages: ["final"],
          stageElapsedMs: {
            final: Math.round(performance.now() - startedAt),
          },
          totalMs: Math.round(performance.now() - startedAt),
          fallback: true,
          running: false,
        });
      } else {
        setPipelineTrace((current) => ({
          ...current,
          totalMs: Math.round(performance.now() - startedAt),
          running: false,
        }));
      }
      setLastResponse(response);
      cartRevisionRef.current += 1;
      setCart(response.cart);
      setDoubleConfirmationToken(
        response.double_confirmation_token ?? null,
      );
      setMessages((current) => [
        ...current,
        { role: "assistant", response },
      ]);
    } catch (error) {
      if (
        sessionIdRef.current === requestSessionId &&
        !isAbortError(error)
      ) {
        setMessages((current) => [
          ...current,
          {
            role: "assistant",
            text:
              error instanceof Error
                ? `Unable to reach the API: ${error.message}`
                : "Unable to reach the API.",
          },
        ]);
      }
      if (sessionIdRef.current === requestSessionId) {
        setPipelineTrace((current) => ({
          ...current,
          totalMs: Math.round(performance.now() - startedAt),
          running: false,
        }));
      }
    } finally {
      if (chatAbortRef.current === controller) {
        chatAbortRef.current = null;
      }
      if (sessionIdRef.current === requestSessionId) {
        setChatLoading(false);
      }
    }
  }

  async function handleAddToCart(
    dishId: string,
    quantity: number,
  ): Promise<boolean> {
    const requestSessionId = sessionIdRef.current;
    setOrderResult(null);
    setCartMutationLoading(true);
    try {
      const response: CartAddResponse = await postCartAdd(
        requestSessionId,
        dishId,
        quantity,
        profile,
      );
      if (sessionIdRef.current !== requestSessionId) return false;
      if (!response.added) {
        const reasons = response.warnings.blocked_reasons?.join(", ");
        const message = reasons
          ? `Item blocked by backend gate: ${reasons}`
          : "Item was not added by the backend gate.";
        setMessages((current) => [
          ...current,
          { role: "assistant", text: message },
        ]);
        return false;
      }
      if (response.cart) {
        cartRevisionRef.current += 1;
        setCart(response.cart);
        setCartError(null);
      }
      setDoubleConfirmationToken(
        response.double_confirmation_token ?? null,
      );
      return true;
    } catch (error) {
      if (sessionIdRef.current === requestSessionId) {
        setMessages((current) => [
          ...current,
          {
            role: "assistant",
            text:
              error instanceof Error
                ? `Unable to add item: ${error.message}`
                : "Unable to add item.",
          },
        ]);
      }
      return false;
    } finally {
      if (sessionIdRef.current === requestSessionId) {
        setCartMutationLoading(false);
      }
    }
  }

  async function handleConfirm(
    confirmed: boolean,
    doubleConfirmed: boolean,
  ): Promise<CartConfirmResponse> {
    const requestSessionId = sessionIdRef.current;
    setConfirmLoading(true);
    try {
      const response = await postCartConfirm(
        requestSessionId,
        confirmed,
        doubleConfirmed,
        doubleConfirmed ? doubleConfirmationToken ?? undefined : undefined,
      );
      if (sessionIdRef.current === requestSessionId) {
        setOrderResult(response);
        if (response.status === "placed") {
          cartRevisionRef.current += 1;
          setCart(EMPTY_CART);
          setDoubleConfirmationToken(null);
        }
      }
      return response;
    } catch (error) {
      const response: CartConfirmResponse = {
        status: "refused",
        subtotal: cart.subtotal,
        reason:
          error instanceof Error ? error.message : "Unable to place order.",
      };
      if (sessionIdRef.current === requestSessionId) {
        setOrderResult(response);
      }
      return response;
    } finally {
      if (sessionIdRef.current === requestSessionId) {
        if (doubleConfirmed) setDoubleConfirmationToken(null);
        setConfirmLoading(false);
      }
    }
  }

  const interactionLoading =
    chatLoading || cartMutationLoading || confirmLoading;

  return (
    <div
      className="app-shell"
      data-last-response-status={lastResponse?.status ?? "idle"}
    >
      <CityHeroBanner
        profile={profile}
        setProfile={setProfile}
        themes={cityThemes}
        onNewSession={startNewSession}
        health={health}
        healthLoading={healthLoading}
        healthError={healthError}
        evalOpen={evalOpen}
        onToggleEval={() => setEvalOpen((current) => !current)}
      />

      <DiscoveryFeed
        profile={profile}
        setProfile={setProfile}
        onAddToCart={(dishId, quantity) => {
          void handleAddToCart(dishId, quantity);
        }}
        loading={interactionLoading}
      />

      <GenieWorkspace
        profile={profile}
        sessionId={sessionId}
        messages={messages}
        response={lastResponse}
        pipelineTrace={pipelineTrace}
        loading={interactionLoading}
        requestInFlight={chatLoading}
        lastApiLatencyMs={lastApiLatencyMs}
        cart={cart}
        cartLoading={cartLoading}
        cartError={cartError}
        doubleConfirmationToken={doubleConfirmationToken}
        orderResult={orderResult}
        confirmLoading={confirmLoading}
        onSendMessage={(text) => void handleSendMessage(text)}
        onCancelMessage={() => chatAbortRef.current?.abort()}
        onAddToCart={handleAddToCart}
        onConfirm={handleConfirm}
        onNewSession={startNewSession}
      />

      <GodModeInspector
        open={evalOpen}
        onClose={() => setEvalOpen(false)}
        profile={profile}
        sessionId={sessionId}
        pipelineTrace={pipelineTrace}
        lastResponse={lastResponse}
      />
    </div>
  );
}
