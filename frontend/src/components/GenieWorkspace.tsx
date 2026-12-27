import { useEffect, useMemo, useState } from "react";
import type {
  ChatPipelineStage,
  ChatResponse,
  CartConfirmResponse,
  CartState,
  DishCandidate,
  PipelineTrace,
  UserProfile,
} from "../types";
import BlockedItemsDrawer from "./BlockedItemsDrawer";
import CheckoutAndOrders from "./CheckoutAndOrders";
import DishCard, { type DishCardData } from "./DishCard";
import Workbench, { type WorkbenchTurn } from "./Workbench";

interface GenieWorkspaceProps {
  profile: UserProfile;
  sessionId: string;
  messages: WorkbenchTurn[];
  response: ChatResponse | null;
  pipelineTrace: PipelineTrace;
  loading: boolean;
  requestInFlight: boolean;
  lastApiLatencyMs: number | null;
  cart: CartState;
  cartLoading: boolean;
  cartError: string | null;
  doubleConfirmationToken: string | null;
  orderResult: CartConfirmResponse | null;
  confirmLoading: boolean;
  focusCartKey: number;
  onSendMessage: (text: string) => void;
  onCancelMessage: () => void;
  onAddToCart: (dishId: string, quantity: number) => Promise<boolean>;
  onConfirm: (
    confirmed: boolean,
    doubleConfirmed: boolean,
  ) => Promise<CartConfirmResponse>;
  onNewSession: () => void;
}

const PIPELINE_STEPS: Array<{
  key: ChatPipelineStage;
  label: string;
}> = [
  { key: "filtering", label: "Filtering" },
  { key: "shielding", label: "Shielding" },
  { key: "reranking", label: "Reranking" },
  { key: "gate_check", label: "Gate check" },
  { key: "final", label: "Final" },
];

function parsedTotalLimit(constraints: Record<string, unknown>): number | null {
  const entry = Object.entries(constraints).find(([key]) =>
    /(?:max.*(?:total|price|budget)|(?:total|price|budget).*max)/i.test(key),
  );
  if (!entry) return null;
  const amount = typeof entry[1] === "number" ? entry[1] : Number(entry[1]);
  return Number.isFinite(amount) ? amount : null;
}

function toCardData(candidate: DishCandidate): DishCardData {
  return {
    id: candidate.dish_id,
    restaurant_id: candidate.restaurant_id,
    restaurant_name: candidate.restaurant_name,
    name: candidate.name,
    price: candidate.price,
    jain_friendly: candidate.jain_friendly,
    allergens: candidate.allergens,
    spice_level: candidate.spice_level,
    prep_minutes: candidate.prep_minutes,
    transit_minutes: candidate.transit_minutes,
    eta_minutes: candidate.eta_minutes,
    rating: candidate.rating,
  };
}

function PipelineStepper({ trace }: { trace: PipelineTrace }) {
  const seen = new Set(trace.stages);
  const currentStage = trace.stages[trace.stages.length - 1];

  return (
    <section className="pipeline-trace panel" aria-labelledby="pipeline-title">
      <header className="pipeline-heading">
        <div>
          <p className="eyebrow mono">LIVE GUARDRAIL TRACE</p>
          <h3 id="pipeline-title">Pipeline</h3>
        </div>
        <span className="pipeline-total mono" role="status" aria-live="polite">
          {trace.running
            ? "IN PROGRESS"
            : trace.fallback
              ? "STREAM FALLBACK"
              : trace.totalMs == null
                ? "READY"
                : `${trace.totalMs} ms`}
        </span>
      </header>
      <ol className="pipeline-steps">
        {PIPELINE_STEPS.map((step) => {
          const current = trace.running && currentStage === step.key;
          const complete = seen.has(step.key) && !current;
          const unavailable = trace.fallback && !seen.has(step.key);
          const elapsed = trace.stageElapsedMs[step.key];
          return (
            <li
              key={step.key}
              className={[
                "pipeline-step",
                current ? "is-active" : "",
                complete ? "is-complete" : "",
                unavailable ? "is-unavailable" : "",
              ]
                .filter(Boolean)
                .join(" ")}
            >
              <span className="pipeline-step-mark" aria-hidden="true">
                {complete ? "✓" : current ? "…" : "·"}
              </span>
              <span>{step.label}</span>
              {elapsed != null && (
                <span className="pipeline-stage-time mono">+{elapsed} ms</span>
              )}
            </li>
          );
        })}
      </ol>
      {trace.fallback && (
        <p className="pipeline-fallback-note">
          Server stage events were unavailable; the response used POST /chat.
        </p>
      )}
      {!trace.running && trace.totalMs != null && !trace.fallback && (
        <p className="pipeline-fallback-note">
          Stage times are elapsed from request start.
        </p>
      )}
    </section>
  );
}

function Telemetry({ response }: { response: ChatResponse | null }) {
  const telemetry = response?.ai_telemetry;
  if (!telemetry) {
    return <p className="telemetry-empty mono">AI TELEMETRY / WAITING FOR RESPONSE</p>;
  }
  return (
    <div className="ai-telemetry" aria-label="AI telemetry">
      <span className="mono">MODE / {telemetry.mode}</span>
      <span className="mono">MODEL / {telemetry.model}</span>
      <span className="mono">LATENCY / {telemetry.latency_ms} ms</span>
      <span className="mono">DROPPED IDS / {telemetry.dropped_invalid_ids}</span>
      {telemetry.fallback_reason && (
        <span className="mono">FALLBACK / {telemetry.fallback_reason}</span>
      )}
    </div>
  );
}

export default function GenieWorkspace({
  profile,
  sessionId,
  messages,
  response,
  pipelineTrace,
  loading,
  requestInFlight,
  lastApiLatencyMs,
  cart,
  cartLoading,
  cartError,
  doubleConfirmationToken,
  orderResult,
  confirmLoading,
  focusCartKey,
  onSendMessage,
  onCancelMessage,
  onAddToCart,
  onConfirm,
  onNewSession,
}: GenieWorkspaceProps) {
  const [activeView, setActiveView] = useState<"chat" | "media_cart">("chat");
  const [blockedOpen, setBlockedOpen] = useState(false);
  useEffect(() => {
    if (focusCartKey > 0) setActiveView("media_cart");
  }, [focusCartKey]);
  const candidates = useMemo(
    () => response?.candidates.map(toCardData) ?? [],
    [response],
  );
  const parsedLimit = response
    ? parsedTotalLimit(response.applied_constraints)
    : null;

  return (
    <section className="genie-workspace" aria-label="Genie concierge workspace">
      <div className="genie-view-tabs" role="tablist" aria-label="Workspace panes">
        <button
          type="button"
          role="tab"
          aria-selected={activeView === "chat"}
          onClick={() => {
            setActiveView("chat");
            setBlockedOpen(false);
          }}
        >
          Genie chat
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeView === "media_cart"}
          onClick={() => setActiveView("media_cart")}
        >
          Picks &amp; cart
        </button>
      </div>

      <div className="genie-workspace-grid">
        {activeView === "chat" ? (
          <div
            className="genie-chat-column"
            role="tabpanel"
            aria-label="Genie chat thread"
          >
            <Workbench
              profile={profile}
              sessionId={sessionId}
              messages={messages}
              loading={loading}
              lastApiLatencyMs={lastApiLatencyMs}
              onSendMessage={onSendMessage}
              onAddToCart={(dishId, quantity) => {
                void onAddToCart(dishId, quantity);
              }}
              onNewSession={onNewSession}
              requestInFlight={requestInFlight}
              onCancelMessage={onCancelMessage}
              workspaceTitle="Genie concierge"
              workspaceEyebrow="01 / GENIE CONCIERGE"
              quickReplies={[
                "Make it two",
                "Pick option 2",
                "Make it Jain",
                "Swap to a safe option",
              ]}
              showResults
            />
          </div>
        ) : (
          <aside
            className="genie-results-column"
            role="tabpanel"
            aria-label="Candidates, checkout, and orders"
          >
            <PipelineStepper trace={pipelineTrace} />
            <section className="genie-candidates panel" aria-labelledby="genie-candidates-title">
              <header className="genie-candidates-heading">
                <div>
                  <p className="eyebrow mono">LIVE / VERIFIED OPTIONS</p>
                  <h2 id="genie-candidates-title">Genie picks</h2>
                </div>
                <button
                  type="button"
                  className="blocked-items-trigger"
                  disabled={
                    !response ||
                    (response.blocked_items.length === 0 &&
                      response.safe_swaps.length === 0)
                  }
                  onClick={() => setBlockedOpen(true)}
                >
                  Blocked / swaps
                  <span className="mono">{response?.blocked_items.length ?? 0}</span>
                </button>
              </header>

              <Telemetry response={response} />
              {response?.tradeoff_summary?.summary && (
                <p className="genie-tradeoff">
                  {response.tradeoff_summary.summary}
                </p>
              )}
              {loading && !response ? (
                <p className="genie-candidates-empty" role="status">
                  Checking safety gates and finding verified options…
                </p>
              ) : candidates.length > 0 ? (
                <div className="genie-candidate-list">
                  {candidates.map((dish, index) => (
                    <DishCard
                      key={dish.id}
                      dish={{
                        ...dish,
                        why_fits:
                          response?.explanations?.[dish.id]?.why_fits,
                      }}
                      compact={index > 0}
                      loading={loading}
                      budgetCap={profile.budget}
                      parsedLimit={parsedLimit}
                      onAddToCart={(dishId, quantity) => {
                        void onAddToCart(dishId, quantity);
                      }}
                    />
                  ))}
                </div>
              ) : (
                <p className="genie-candidates-empty" role="status">
                  {response?.status === "clarify"
                    ? `Genie needs more detail before showing safe picks. ${response.reply}`
                    : response?.status === "refused"
                      ? `The request was refused and no picks are available. ${response.reply}`
                      : response
                        ? "No safe candidates for this turn. Review the gate results or try a follow-up."
                        : "Describe what you would like to order and the verified options will appear here."}
                </p>
              )}
            </section>

            <CheckoutAndOrders
              sessionId={sessionId}
              profile={profile}
              cart={cart}
              cartLoading={cartLoading}
              cartError={cartError}
              appliedConstraints={response?.applied_constraints ?? null}
              doubleConfirmationToken={doubleConfirmationToken}
              orderResult={orderResult}
              confirmLoading={confirmLoading}
              loading={loading}
              onAddToCart={onAddToCart}
              onConfirm={onConfirm}
            />
          </aside>
        )}
      </div>

      {activeView === "media_cart" && (
        <BlockedItemsDrawer
          open={blockedOpen}
          response={response}
          loading={loading}
          onClose={() => setBlockedOpen(false)}
          onSwapAdd={onAddToCart}
        />
      )}
    </section>
  );
}
