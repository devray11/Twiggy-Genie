import { useEffect, useState } from "react";
import {
  cancelOrder as cancelOrderRequest,
  getOrder,
  getOrders,
} from "../api";
import { OrderLedgerSkeleton } from "./Skeletons";
import type {
  CartConfirmResponse,
  CartState,
  Order,
} from "../types";

interface ReceiptPanelProps {
  cart: CartState;
  doubleConfirmationToken: string | null;
  onConfirm: (confirmed: boolean, doubleConfirmed: boolean) => void;
  orderResult: CartConfirmResponse | null;
  confirmLoading: boolean;
}

export default function ReceiptPanel({
  cart,
  doubleConfirmationToken,
  onConfirm,
  orderResult,
  confirmLoading,
}: ReceiptPanelProps) {
  const [doubleVerified, setDoubleVerified] = useState(false);
  const [orders, setOrders] = useState<Order[]>([]);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);

  useEffect(() => {
    setDoubleVerified(false);
  }, [cart.subtotal, cart.requires_double_confirmation]);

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
            error instanceof Error ? error.message : "Unable to load orders",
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
            error instanceof Error ? error.message : "Unable to refresh orders",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [orderResult]);

  async function cancelOrder(orderId: string) {
    setCancelError(null);
    try {
      const cancelled = await cancelOrderRequest(orderId);
      setOrders((current) =>
        current.map((order) =>
          order.order_id === cancelled.order_id ? cancelled : order,
        ),
      );
    } catch (error) {
      setCancelError(
        error instanceof Error ? error.message : "Unable to cancel order",
      );
    }
  }

  async function showOrder(orderId: string) {
    setOrdersError(null);
    try {
      setSelectedOrder(await getOrder(orderId));
    } catch (error) {
      setOrdersError(
        error instanceof Error ? error.message : "Unable to load order details",
      );
    }
  }

  const highValue = cart.subtotal > 2000;
  const doubleConfirmationStarted =
    orderResult?.status === "needs_double_confirmation";

  return (
    <aside className="receipt-pane panel" aria-labelledby="receipt-title">
      <div className="pane-heading receipt-heading">
        <div>
          <p className="eyebrow mono">03 / RECEIPT</p>
          <h2 id="receipt-title">Order Ledger</h2>
        </div>
        <span className="receipt-count mono">
          {cart.items.length} {cart.items.length === 1 ? "ITEM" : "ITEMS"}
        </span>
      </div>

      <div className="receipt-total-row">
        <span className="eyebrow mono">SUBTOTAL</span>
        <strong className="receipt-total mono">
          ₹{cart.subtotal.toLocaleString("en-IN")}
        </strong>
      </div>

      {cart.items.length === 0 ? (
        <div className="receipt-empty">
          <span className="empty-ledger-mark mono">—</span>
          <p>Empty ledger</p>
          <span>Add a safe candidate to begin the confirmation gate.</span>
        </div>
      ) : (
        <div className="cart-ledger">
          {cart.items.map((item) => (
            <div className="cart-row" key={`${item.restaurant_id}-${item.dish_id}`}>
              <div>
                <span className="cart-dish-id mono">{item.dish_id}</span>
                <strong>{item.name}</strong>
                <span className="cart-quantity mono">
                  {item.quantity} × ₹{item.unit_price.toLocaleString("en-IN")}
                </span>
              </div>
              <strong className="line-total mono">
                ₹{item.line_total.toLocaleString("en-IN")}
              </strong>
            </div>
          ))}
        </div>
      )}

      <div className="safety-audit">
        <p className="eyebrow mono">SAFETY AUDIT</p>
        <ul>
          <li>
            <span className="audit-check">✓</span>
            <span>Open restaurants verified</span>
          </li>
          <li>
            <span className="audit-check">✓</span>
            <span>Diet &amp; allergen rules passed</span>
          </li>
          <li>
            <span className="audit-check">✓</span>
            <span>Human confirmation required</span>
          </li>
          <li className={cart.requires_double_confirmation ? "is-required" : ""}>
            <span
              className={`audit-check${cart.requires_double_confirmation ? " is-amber" : ""}`}
            >
              {cart.requires_double_confirmation ? "!" : "—"}
            </span>
            <span>Double-confirmation (&gt; ₹2,000)</span>
          </li>
        </ul>
      </div>

      {cart.items.length > 0 && (
        <div className="confirmation-gate">
          {highValue && cart.requires_double_confirmation ? (
            <>
              {!doubleConfirmationStarted ? (
                <button
                  type="button"
                  className="confirm-button double-confirm"
                  disabled={confirmLoading}
                  onClick={() => onConfirm(true, false)}
                >
                  {confirmLoading ? "Checking…" : "Review Order Over ₹2,000"}
                </button>
              ) : (
                <>
                  <p className="double-confirm-notice">
                    First confirmation recorded. Verify again to place this
                    high-value order.
                  </p>
                  <label className="double-confirm-step">
                    <input
                      type="checkbox"
                      checked={doubleVerified}
                      onChange={(event) =>
                        setDoubleVerified(event.target.checked)
                      }
                    />
                    <span>I confirm this order above ₹2,000 a second time</span>
                  </label>
                  <button
                    type="button"
                    className="confirm-button double-confirm"
                    disabled={
                      !doubleVerified ||
                      confirmLoading ||
                      doubleConfirmationToken === null
                    }
                    onClick={() => onConfirm(true, true)}
                  >
                    {confirmLoading
                      ? "Placing order…"
                      : "Double-Confirm & Place Order"}
                  </button>
                </>
              )}
            </>
          ) : (
            <button
              type="button"
              className="confirm-button"
              disabled={confirmLoading}
              onClick={() => onConfirm(true, false)}
            >
              {confirmLoading
                ? "Placing order…"
                : "Confirm & Place Order"}
            </button>
          )}
        </div>
      )}

      {orderResult?.status === "placed" && (
        <div className="placed-stamp">
          <div>
            <span className="placed-check">✓</span>
            <strong>Order placed</strong>
          </div>
          <dl>
            <div>
              <dt>Order ID</dt>
              <dd className="mono">{orderResult.order_id}</dd>
            </div>
            <div>
              <dt>Subtotal</dt>
              <dd className="mono">
                ₹{orderResult.subtotal.toLocaleString("en-IN")}
              </dd>
            </div>
            <div>
              <dt>ETA</dt>
              <dd className="mono">{orderResult.eta_minutes} min</dd>
            </div>
          </dl>
        </div>
      )}

      {doubleConfirmationToken && (
        <span className="token-state mono">
          HIGH-VALUE TOKEN / READY
        </span>
      )}
      {orderResult && orderResult.status !== "placed" && (
        <p className="order-feedback" role="status">
          {orderResult.status === "needs_double_confirmation"
            ? "Second confirmation is required before this order can be placed."
            : orderResult.reason ?? `Order status: ${orderResult.status}`}
        </p>
      )}

      <section className="recent-orders" aria-labelledby="recent-orders-title">
        <div className="recent-orders-heading">
          <p id="recent-orders-title" className="eyebrow mono">RECENT ORDERS</p>
          {ordersLoading && <span className="mono">LOADING</span>}
        </div>
        {ordersLoading && orders.length === 0 && <OrderLedgerSkeleton />}
        {ordersError && <p className="order-feedback">{ordersError}</p>}
        {cancelError && <p className="order-feedback">{cancelError}</p>}
        {orders.length === 0 ? (
          <p className="recent-orders-empty">No recent orders.</p>
        ) : (
          <div className="order-list">
            {orders.map((order) => (
              <div className="order-row" key={order.order_id}>
                <div>
                  <button
                    type="button"
                    className="order-detail-link mono"
                    onClick={() => showOrder(order.order_id)}
                  >
                    {order.order_id}
                  </button>
                  <span className={`order-status ${order.status}`}>
                    {order.status}
                  </span>
                </div>
                <span className="mono">
                  ₹{order.subtotal.toLocaleString("en-IN")}
                </span>
                <span className="mono">{order.eta_minutes} min</span>
                {order.status === "placed" && (
                  <button
                    type="button"
                    className="cancel-order"
                    onClick={() => cancelOrder(order.order_id)}
                  >
                    Cancel
                  </button>
                )}
              </div>
            ))}
          </div>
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
      </section>
    </aside>
  );
}
