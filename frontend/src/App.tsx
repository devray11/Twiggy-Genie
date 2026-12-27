import { useEffect, useState } from "react";
import TopBar from "./components/TopBar";
import Workbench, {
  type WorkbenchTurn,
} from "./components/Workbench";
import ReceiptPanel from "./components/ReceiptPanel";
import EvalDrawer from "./components/EvalDrawer";
import {
  getHealth,
  postCartAdd,
  postCartConfirm,
  postChat,
  subscribeToApiLatency,
} from "./api";
import type {
  CartConfirmResponse,
  CartState,
  ChatResponse,
  HealthResponse,
  UserProfile,
} from "./types";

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

export default function App() {
  const [profile, setProfile] = useState<UserProfile>(INITIAL_PROFILE);
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [lastApiLatencyMs, setLastApiLatencyMs] = useState<number | null>(null);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [doubleConfirmationToken, setDoubleConfirmationToken] = useState<
    string | null
  >(null);
  const [lastResponse, setLastResponse] = useState<ChatResponse | null>(null);
  const [evalOpen, setEvalOpen] = useState(false);
  const [messages, setMessages] = useState<WorkbenchTurn[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [confirmLoading, setConfirmLoading] = useState(false);
  const [orderResult, setOrderResult] =
    useState<CartConfirmResponse | null>(null);

  useEffect(() => {
    const unsubscribe = subscribeToApiLatency(setLastApiLatencyMs);
    return unsubscribe;
  }, []);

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

  function startNewSession() {
    setSessionId(crypto.randomUUID());
    setCart(EMPTY_CART);
    setDoubleConfirmationToken(null);
    setLastResponse(null);
    setMessages([]);
    setOrderResult(null);
  }

  async function handleSendMessage(text: string) {
    setMessages((current) => [...current, { role: "user", text }]);
    setChatLoading(true);
    setOrderResult(null);

    try {
      const response = await postChat(sessionId, text, profile);
      setLastResponse(response);
      setCart(response.cart);
      setMessages((current) => [
        ...current,
        { role: "assistant", response },
      ]);
    } catch (error) {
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
    } finally {
      setChatLoading(false);
    }
  }

  async function handleAddToCart(dishId: string, quantity: number) {
    setOrderResult(null);
    setChatLoading(true);
    try {
      const response = await postCartAdd(
        sessionId,
        dishId,
        quantity,
        profile,
      );
      if (!response.added) {
        const reasons = response.warnings.blocked_reasons?.join(", ");
        throw new Error(reasons ? `Item blocked: ${reasons}` : "Item was not added");
      }
      if (response.cart) {
        setCart(response.cart);
      }
      setDoubleConfirmationToken(
        response.double_confirmation_token ?? null,
      );
    } catch (error) {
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
    } finally {
      setChatLoading(false);
    }
  }

  async function handleConfirm(confirmed: boolean, doubleConfirmed: boolean) {
    setConfirmLoading(true);
    setOrderResult(null);
    try {
      const response = await postCartConfirm(
        sessionId,
        confirmed,
        doubleConfirmed,
        doubleConfirmed ? doubleConfirmationToken ?? undefined : undefined,
      );
      setOrderResult(response);
      if (response.status === "placed") {
        setCart(EMPTY_CART);
        setDoubleConfirmationToken(null);
      }
    } catch (error) {
      setOrderResult({
        status: "refused",
        subtotal: cart.subtotal,
        reason:
          error instanceof Error ? error.message : "Unable to place order",
      });
    } finally {
      setConfirmLoading(false);
    }
  }

  return (
    <div
      className="app-shell"
      data-last-response-status={lastResponse?.status ?? "idle"}
    >
      <TopBar
        profile={profile}
        setProfile={setProfile}
        onNewSession={startNewSession}
        health={health}
        healthLoading={healthLoading}
        healthError={healthError}
        evalOpen={evalOpen}
        onToggleEval={() => setEvalOpen((current) => !current)}
      />

      <main className="ledger-layout">
        <Workbench
          profile={profile}
          sessionId={sessionId}
          messages={messages}
          loading={chatLoading || confirmLoading}
          lastApiLatencyMs={lastApiLatencyMs}
          onSendMessage={handleSendMessage}
          onAddToCart={handleAddToCart}
          onNewSession={startNewSession}
        />
        <ReceiptPanel
          cart={cart}
          doubleConfirmationToken={doubleConfirmationToken}
          onConfirm={handleConfirm}
          orderResult={orderResult}
          confirmLoading={confirmLoading}
        />
      </main>

      <EvalDrawer
        open={evalOpen}
        onClose={() => setEvalOpen(false)}
      />
    </div>
  );
}
