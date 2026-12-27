import { useEffect, useRef, useState } from "react";
import type { ChatResponse, SafeSwap } from "../types";

interface BlockedItemsDrawerProps {
  open: boolean;
  response: ChatResponse | null;
  loading: boolean;
  onClose: () => void;
  onSwapAdd: (dishId: string, quantity: number) => Promise<boolean>;
}

function formatPriceDelta(value: number | undefined): string {
  if (value == null) return "Price difference unavailable";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}₹${Math.abs(value).toLocaleString("en-IN")}`;
}

export default function BlockedItemsDrawer({
  open,
  response,
  loading,
  onClose,
  onSwapAdd,
}: BlockedItemsDrawerProps) {
  const [busySwapId, setBusySwapId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    returnFocusRef.current = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      returnFocusRef.current?.focus();
    };
  }, [open]);

  if (!open || !response) return null;

  async function addSwap(swap: SafeSwap) {
    setBusySwapId(swap.dish_id);
    setNotice(null);
    try {
      const added = await onSwapAdd(swap.dish_id, 1);
      if (added) {
        setNotice(`${swap.name} passed the cart gate and was added.`);
      } else {
        setNotice(`${swap.name} was not added. The backend gate rejected it.`);
      }
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "The swap could not be verified.",
      );
    } finally {
      setBusySwapId(null);
    }
  }

  return (
    <div className="blocked-drawer-backdrop">
      <aside
        className="blocked-items-drawer panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="blocked-drawer-title"
      >
        <header className="blocked-drawer-heading">
          <div>
            <p className="eyebrow mono">GATE REVIEW / {response.blocked_items.length} BLOCKED</p>
            <h2 id="blocked-drawer-title">Blocked items &amp; safe swaps</h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            className="eval-close"
            aria-label="Close blocked items"
            onClick={onClose}
          >
            ×
          </button>
        </header>

        {response.tradeoff_summary?.summary ? (
          <p className="blocked-tradeoff">
            {response.tradeoff_summary.summary}
          </p>
        ) : (
          <p className="blocked-tradeoff" role="status">
            BU3 trade-off summary was not included in this response; review each
            swap rationale and price delta below.
          </p>
        )}

        <section className="blocked-drawer-section" aria-label="Blocked items">
          {response.blocked_items.length === 0 ? (
            <p>No items were blocked for this request.</p>
          ) : (
            response.blocked_items.map((item) => (
              <article className="blocked-drawer-item" key={item.dish_id}>
                <div className="blocked-drawer-item-title">
                  <strong>{item.name}</strong>
                  <span className="mono">{item.dish_id}</span>
                </div>
                <span className="mono">VENUE / {item.restaurant_id}</span>
                <div className="blocked-reason-list" aria-label="Exact gate reasons">
                  {item.blocked_reasons.map((reason) => (
                    <code key={reason}>{reason}</code>
                  ))}
                </div>
              </article>
            ))
          )}
        </section>

        <section className="blocked-drawer-section" aria-labelledby="safe-swaps-title">
          <div className="blocked-drawer-section-heading">
            <h3 id="safe-swaps-title">Backend-verified safe swaps</h3>
            <span className="mono">{response.safe_swaps.length} OPTIONS</span>
          </div>
          {response.safe_swaps.length === 0 ? (
            <p>No safe swap was returned for this request.</p>
          ) : (
            <div className="blocked-swap-list">
              {response.safe_swaps.map((swap) => {
                const explanation =
                  response.swap_explanations?.[swap.dish_id];
                return (
                  <article className="blocked-swap-card" key={swap.dish_id}>
                    <div className="blocked-drawer-item-title">
                      <strong>{swap.name}</strong>
                      <span className="mono">₹{swap.price.toLocaleString("en-IN")}</span>
                    </div>
                    <span className="blocked-swap-venue">
                      {swap.restaurant_name} · {swap.restaurant_id}
                    </span>
                    {explanation?.rationale && (
                      <p>{explanation.rationale}</p>
                    )}
                    <div className="blocked-swap-meta mono">
                      <span>PRICE DELTA / {formatPriceDelta(explanation?.price_delta)}</span>
                      <span>ETA / {swap.eta_minutes} MIN</span>
                    </div>
                    <button
                      type="button"
                      className="blocked-swap-add"
                      disabled={loading || busySwapId !== null}
                      onClick={() => void addSwap(swap)}
                    >
                      {busySwapId === swap.dish_id ? "Rechecking gates…" : "Swap & Add"}
                    </button>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {notice && <p className="blocked-drawer-notice" role="status">{notice}</p>}
      </aside>
    </div>
  );
}
