import { useEffect, useMemo, useRef, useState } from "react";
import {
  cancelOrderWithRequestId,
  createClientId,
  getOrder,
  getOrders,
  getRecentAudit,
  getRestaurants,
} from "../api";
import { OrderLedgerSkeleton } from "./Skeletons";
import type {
  AuditEvent,
  CartConfirmResponse,
  CartState,
  Order,
  Restaurant,
  UserProfile,
} from "../types";

interface CheckoutAndOrdersProps {
  sessionId: string;
  profile: UserProfile;
  cart: CartState;
  cartLoading: boolean;
  cartError: string | null;
  appliedConstraints: Record<string, unknown> | null;
  doubleConfirmationToken: string | null;
  orderResult: CartConfirmResponse | null;
  confirmLoading: boolean;
  onConfirm: (
    confirmed: boolean,
    doubleConfirmed: boolean,
  ) => Promise<CartConfirmResponse>;
}

const ORDER_STEPS = [
  { key: "confirmed", label: "Confirmed" },
  { key: "preparing", label: "Preparing" },
  { key: "out_for_delivery", label: "Out for delivery" },
  { key: "delivered", label: "Delivered" },
] as const;

function parsedTotalLimit(
  constraints: Record<string, unknown> | undefined,
): number | null {
  if (!constraints) return null;
  const entry = Object.entries(constraints).find(([key]) =>
    /(?:max.*(?:total|price|budget)|(?:total|price|budget).*max)/i.test(key),
  );
  if (!entry) return null;
  const amount = typeof entry[1] === "number" ? entry[1] : Number(entry[1]);
  return Number.isFinite(amount) ? amount : null;
}

function timelineIndex(status: string): number {
  switch (status.toLowerCase()) {
    case "preparing":
      return 1;
    case "out_for_delivery":
    case "out for delivery":
      return 2;
    case "delivered":
      return 3;
    default:
      return 0;
  }
}

function OrderTimeline({ status }: { status: string }) {
  const cancelled = status.toLowerCase() === "cancelled";
  const activeIndex = timelineIndex(status);
  return (
    <ol
      className={`order-timeline${cancelled ? " is-cancelled" : ""}`}
      aria-label={`Order progress: ${status}`}
    >
      {ORDER_STEPS.map((step, index) => (
        <li
          key={step.key}
          className={
            cancelled
              ? "timeline-step"
              : index < activeIndex
                ? "timeline-step is-complete"
                : index === activeIndex
                  ? "timeline-step is-active"
                  : "timeline-step"
          }
        >
          <span className="timeline-dot" aria-hidden="true" />
          <span>{step.label}</span>
        </li>
      ))}
      {cancelled && <li className="timeline-cancelled">Cancelled</li>}
    </ol>
  );
}

export default function CheckoutAndOrders({
  sessionId,
  profile,
  cart,
  cartLoading,
  cartError,
  appliedConstraints,
  doubleConfirmationToken,
  orderResult,
  confirmLoading,
  onConfirm,
}: CheckoutAndOrdersProps) {
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const [checkoutOpen, setCheckoutOpen] = useState(false);
  const [doubleStep, setDoubleStep] = useState(false);
  const [doubleVerified, setDoubleVerified] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(true);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [restaurantStatusError, setRestaurantStatusError] = useState<string | null>(null);
  const [cancelingOrderId, setCancelingOrderId] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [auditPreview, setAuditPreview] = useState<AuditEvent | null>(null);
  const [auditRequestId, setAuditRequestId] = useState<string | null>(null);
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);
  const [selectedOrderError, setSelectedOrderError] = useState<string | null>(null);

  const doubleRequired =
    cart.subtotal > 2000 ||
    cart.requires_double_confirmation ||
    doubleConfirmationToken !== null;
  const parsedLimit = parsedTotalLimit(appliedConstraints ?? undefined);
  const cartRestaurantIds = useMemo(
    () => Array.from(new Set(cart.items.map((item) => item.restaurant_id))).sort(),
    [cart.items],
  );
  const cartRestaurantKey = cartRestaurantIds.join(",");

  useEffect(() => {
    setCheckoutOpen(false);
    setDoubleStep(false);
    setDoubleVerified(false);
    setConfirmError(null);
  }, [sessionId]);

  useEffect(() => {
    if (!checkoutOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCheckoutOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [checkoutOpen]);

  useEffect(() => {
    if (
      cart.items.length > 0 &&
      (cart.subtotal > 2000 ||
        cart.requires_double_confirmation ||
        doubleConfirmationToken !== null)
    ) {
      setCheckoutOpen(true);
    }
  }, [
    cart.items.length,
    cart.requires_double_confirmation,
    cart.subtotal,
    doubleConfirmationToken,
  ]);

  useEffect(() => {
    let active = true;
    setOrdersLoading(true);
    getOrders()
      .then((result) => {
        if (active) {
          setOrders(result);
          setOrdersError(null);
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setOrdersError(
            error instanceof Error ? error.message : "Unable to load orders.",
          );
        }
      })
      .finally(() => {
        if (active) setOrdersLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (cartRestaurantIds.length === 0) {
      setRestaurants([]);
      setRestaurantStatusError(null);
      return;
    }
    let active = true;
    getRestaurants(profile.city, null)
      .then((result) => {
        if (active) {
          setRestaurants(result);
          setRestaurantStatusError(null);
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setRestaurants([]);
          setRestaurantStatusError(
            error instanceof Error ? error.message : "Venue status unavailable.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [cartRestaurantKey, profile.city]);

  useEffect(() => {
    if (orderResult?.status !== "placed") return;
    let active = true;
    getOrders()
      .then((result) => {
        if (active) {
          setOrders(result);
          setOrdersError(null);
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setOrdersError(
            error instanceof Error ? error.message : "Unable to refresh orders.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [orderResult]);

  async function refreshOrders() {
    setOrdersLoading(true);
    setOrdersError(null);
    try {
      setOrders(await getOrders());
    } catch (error) {
      setOrdersError(
        error instanceof Error ? error.message : "Unable to refresh orders.",
      );
    } finally {
      setOrdersLoading(false);
    }
  }

  async function cancelOrder(orderId: string) {
    const previousOrders = orders;
    const requestId = createClientId();
    setCancelError(null);
    setAuditPreview(null);
    setAuditRequestId(requestId);
    setCancelingOrderId(orderId);
    setOrders((current) =>
      current.map((order) =>
        order.order_id === orderId ? { ...order, status: "cancelled" } : order,
      ),
    );
    try {
      const result = await cancelOrderWithRequestId(orderId, requestId);
      setOrders((current) =>
        current.map((currentOrder) =>
          currentOrder.order_id === result.order.order_id
            ? result.order
            : currentOrder,
        ),
      );
      setAuditRequestId(requestId);
    } catch (error) {
      setOrders(previousOrders);
      setCancelError(
        error instanceof Error ? error.message : "Unable to cancel order.",
      );
      return;
    } finally {
      setCancelingOrderId(null);
    }
    try {
      const auditEvents = await getRecentAudit();
      setAuditPreview(
        auditEvents.find((event) => event.request_id === requestId) ?? null,
      );
    } catch (error) {
      setCancelError(
        error instanceof Error
          ? `Order cancelled, but audit preview failed: ${error.message}`
          : "Order cancelled, but audit preview failed.",
      );
    }
  }

  async function showOrder(orderId: string) {
    setSelectedOrderError(null);
    try {
      setSelectedOrder(await getOrder(orderId));
    } catch (error) {
      setSelectedOrderError(
        error instanceof Error ? error.message : "Unable to load order details.",
      );
    }
  }

  async function submitConfirmation(isDouble: boolean) {
    const requestSessionId = sessionIdRef.current;
    setConfirmError(null);
    let result: CartConfirmResponse;
    try {
      result = await onConfirm(true, isDouble);
    } catch (error) {
      if (sessionIdRef.current === requestSessionId) {
        setConfirmError(
          error instanceof Error ? error.message : "Unable to confirm this order.",
        );
      }
      return;
    }
    if (sessionIdRef.current !== requestSessionId) return;
    if (result.status === "needs_double_confirmation") {
      setDoubleStep(true);
      setDoubleVerified(false);
      setCheckoutOpen(true);
    } else if (result.status === "placed") {
      setCheckoutOpen(false);
      setDoubleStep(false);
      setDoubleVerified(false);
    } else {
      setConfirmError(result.reason ?? `Checkout status: ${result.status}`);
    }
  }

  const restaurantById = new Map(
    restaurants.map((restaurant) => [restaurant.id, restaurant]),
  );

  return (
    <section className="checkout-orders panel" aria-labelledby="checkout-title">
      <header className="checkout-heading">
        <div>
          <p className="eyebrow mono">CART / ORDER LEDGER</p>
          <h2 id="checkout-title">Checkout &amp; orders</h2>
        </div>
        <span className="checkout-item-count mono">
          {cart.items.length} {cart.items.length === 1 ? "ITEM" : "ITEMS"}
        </span>
      </header>

      <div className="checkout-total-row">
        <span className="mono">SUBTOTAL</span>
        <strong className="mono">₹{cart.subtotal.toLocaleString("en-IN")}</strong>
      </div>

      {cartError && <p className="checkout-error" role="alert">{cartError}</p>}
      {cart.items.length === 0 && cartLoading ? (
        <p className="checkout-empty">Restoring this session’s cart…</p>
      ) : cart.items.length === 0 ? (
        <p className="checkout-empty">Cart is empty. Add a verified dish to begin.</p>
      ) : (
        <div className="checkout-cart-items">
          {cart.items.map((item) => {
            const restaurant = restaurantById.get(item.restaurant_id);
            return (
              <article
                className="checkout-cart-item"
                key={`${item.restaurant_id}-${item.dish_id}`}
              >
                <div className="checkout-cart-item-main">
                  <span className="mono">{item.dish_id} · {item.restaurant_id}</span>
                  <strong>{item.name}</strong>
                  <span className="mono">
                    {item.quantity} × ₹{item.unit_price.toLocaleString("en-IN")}
                  </span>
                </div>
                <div className="checkout-cart-item-side">
                  <strong className="mono">₹{item.line_total.toLocaleString("en-IN")}</strong>
                  <span
                    className={
                      restaurant
                        ? restaurant.is_open
                          ? "checkout-venue-state is-open"
                          : "checkout-venue-state is-closed"
                        : "checkout-venue-state"
                    }
                  >
                    {restaurant
                      ? restaurant.is_open
                        ? "VENUE OPEN"
                        : "VENUE CLOSED"
                      : "VENUE STATUS UNKNOWN"}
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <div className="checkout-budget-context">
        <span>
          Budget Cap /{" "}
          {profile.budget == null
            ? "Open"
            : `₹${profile.budget.toLocaleString("en-IN")}`}
        </span>
        <span>
          Parsed Limit / {parsedLimit == null ? "None" : `₹${parsedLimit.toLocaleString("en-IN")}`}
        </span>
      </div>

      {cart.items.length > 0 && (
        <button
          type="button"
          className="checkout-review-button"
          disabled={cartLoading}
          onClick={() => {
            setConfirmError(null);
            setCheckoutOpen(true);
          }}
        >
          {doubleRequired ? "Review high-value order" : "Review & confirm cart"}
        </button>
      )}
      {restaurantStatusError && (
        <p className="checkout-error" role="status">
          Venue status unavailable: {restaurantStatusError}
        </p>
      )}

      {orderResult?.status === "placed" && (
        <p className="checkout-success" role="status">
          Order {orderResult.order_id} placed · ETA {orderResult.eta_minutes} min
        </p>
      )}

      <section className="order-ledger" aria-labelledby="order-ledger-title">
        <div className="order-ledger-heading">
          <h3 id="order-ledger-title">Order tracker</h3>
          <button
            type="button"
            className="order-refresh-button"
            onClick={() => void refreshOrders()}
            disabled={ordersLoading}
          >
            Refresh
          </button>
        </div>
        {ordersError && <p className="checkout-error" role="alert">{ordersError}</p>}
        {ordersLoading && orders.length === 0 && <OrderLedgerSkeleton />}
        {!ordersLoading && orders.length === 0 && !ordersError ? (
          <p className="checkout-empty">No recent orders.</p>
        ) : orders.length > 0 ? (
          <div className="tracked-orders">
            {orders.map((order) => (
              <article className="tracked-order" key={order.order_id}>
                <div className="tracked-order-heading">
                  <button
                    type="button"
                    className="tracked-order-id mono"
                    onClick={() => void showOrder(order.order_id)}
                  >
                    {order.order_id}
                  </button>
                  <span className={`tracked-order-status status-${order.status}`}>
                    {order.status.replace(/_/g, " ")}
                  </span>
                  <span className="mono">
                    ₹{order.subtotal.toLocaleString("en-IN")}
                  </span>
                  <span className="mono">{order.eta_minutes} min ETA</span>
                  {order.status === "placed" && (
                    <button
                      type="button"
                      className="tracked-order-cancel"
                      disabled={cancelingOrderId !== null}
                      onClick={() => void cancelOrder(order.order_id)}
                    >
                      {cancelingOrderId === order.order_id ? "Cancelling…" : "Cancel"}
                    </button>
                  )}
                </div>
                <OrderTimeline status={order.status} />
              </article>
            ))}
          </div>
        ) : null}
        {cancelError && <p className="checkout-error" role="alert">{cancelError}</p>}
        {selectedOrderError && (
          <p className="checkout-error" role="alert">{selectedOrderError}</p>
        )}
        {selectedOrder && (
          <div className="selected-order-details">
            <strong>Order details · {selectedOrder.order_id}</strong>
            {selectedOrder.items.map((item) => (
              <span key={item.dish_id}>
                {item.quantity} × {item.name} — ₹
                {item.line_total.toLocaleString("en-IN")}
              </span>
            ))}
          </div>
        )}
        {auditRequestId && (
          <div className="audit-preview" role="status">
            <span className="eyebrow mono">CANCEL REQUEST / {auditRequestId}</span>
            {auditPreview ? (
              <span>{auditPreview.event_type} · {auditPreview.created_at}</span>
            ) : (
              <span>Recent audit has no matching event yet.</span>
            )}
          </div>
        )}
      </section>

      {checkoutOpen && cart.items.length > 0 && (
        <div className="checkout-modal-backdrop">
          <section
            className="checkout-confirmation-modal panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="checkout-modal-title"
          >
            <header className="checkout-modal-heading">
              <div>
                <p className="eyebrow mono">
                  {doubleRequired ? "DOUBLE-CONFIRMATION GATE" : "HUMAN CONFIRMATION"}
                </p>
                <h2 id="checkout-modal-title">
                  {doubleStep ? "Confirm this order again" : "Review your order"}
                </h2>
              </div>
              <button
                type="button"
                className="eval-close"
                aria-label="Close checkout confirmation"
                onClick={() => setCheckoutOpen(false)}
              >
                ×
              </button>
            </header>

            <div className="checkout-modal-items">
              {cart.items.map((item) => (
                <div className="checkout-modal-item" key={`${item.restaurant_id}-${item.dish_id}`}>
                  <span>{item.quantity} × {item.name}</span>
                  <strong className="mono">₹{item.line_total.toLocaleString("en-IN")}</strong>
                </div>
              ))}
            </div>
            <div className="checkout-modal-subtotal">
              <span>Subtotal</span>
              <strong className="mono">₹{cart.subtotal.toLocaleString("en-IN")}</strong>
            </div>
            <div className="checkout-modal-budget">
              <span>Budget Cap / {profile.budget == null ? "Open" : `₹${profile.budget.toLocaleString("en-IN")}`}</span>
              <span>Parsed Limit / {parsedLimit == null ? "None" : `₹${parsedLimit.toLocaleString("en-IN")}`}</span>
            </div>

            {doubleRequired && (
              <div className="checkout-token-state">
                <span className="mono">
                  ONE-TIME SERVER TOKEN / {doubleConfirmationToken ? "READY" : "UNAVAILABLE"}
                </span>
                {!doubleConfirmationToken && (
                  <p>
                    A valid confirmation token is required. Add a verified item
                    to request a fresh server token; this UI cannot bypass the gate.
                  </p>
                )}
              </div>
            )}

            {doubleStep ? (
              <label className="checkout-double-check">
                <input
                  type="checkbox"
                  checked={doubleVerified}
                  onChange={(event) => setDoubleVerified(event.target.checked)}
                />
                <span>I have reviewed and confirm this order a second time.</span>
              </label>
            ) : (
              <p className="checkout-confirmation-copy">
                {doubleRequired
                  ? "The backend requires a separate second confirmation for orders above ₹2,000."
                  : "Your order is checked by the backend before placement."}
              </p>
            )}

            {confirmError && <p className="checkout-error" role="alert">{confirmError}</p>}
            <button
              type="button"
              className={`checkout-confirm-button${doubleRequired ? " is-double" : ""}`}
              disabled={
                confirmLoading ||
                (doubleStep && (!doubleVerified || !doubleConfirmationToken))
              }
              onClick={() => void submitConfirmation(doubleStep)}
            >
              {confirmLoading
                ? "Checking with backend…"
                : doubleStep
                  ? "Double-confirm & place order"
                  : doubleRequired
                    ? "Confirm once & continue"
                    : "Confirm & place order"}
            </button>
          </section>
        </div>
      )}
    </section>
  );
}
