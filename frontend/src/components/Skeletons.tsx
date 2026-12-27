import { useEffect, useState } from "react";

function SkeletonLine({ className = "" }: { className?: string }) {
  return <span className={`skeleton-line ${className}`} aria-hidden="true" />;
}

export function HeroBannerSkeleton() {
  return (
    <div className="hero-banner-skeleton" aria-hidden="true">
      <SkeletonLine className="skeleton-kicker" />
      <SkeletonLine className="skeleton-title" />
      <SkeletonLine className="skeleton-subtitle" />
    </div>
  );
}

export function CuisineStripSkeleton() {
  return (
    <div className="cuisine-strip-skeleton" aria-hidden="true">
      {[0, 1, 2, 3, 4].map((item) => (
        <SkeletonLine key={item} />
      ))}
    </div>
  );
}

export function RestaurantCardSkeleton() {
  return (
    <div className="restaurant-card-skeleton" aria-hidden="true">
      <div className="skeleton-image" />
      <SkeletonLine className="skeleton-title" />
      <SkeletonLine className="skeleton-subtitle" />
    </div>
  );
}

export function DishCardSkeleton() {
  return (
    <div className="dish-card-skeleton" aria-hidden="true">
      <SkeletonLine className="skeleton-title" />
      <SkeletonLine className="skeleton-subtitle" />
      <SkeletonLine className="skeleton-price" />
    </div>
  );
}

export function OrderLedgerSkeleton() {
  return (
    <div className="order-ledger-skeleton" aria-hidden="true">
      {[0, 1, 2].map((item) => (
        <div className="order-skeleton-row" key={item}>
          <SkeletonLine className="skeleton-title" />
          <SkeletonLine className="skeleton-price" />
        </div>
      ))}
    </div>
  );
}

export function SafetyAuditSkeleton() {
  return (
    <div className="safety-audit-skeleton" aria-hidden="true">
      {[0, 1, 2, 3].map((item) => (
        <div className="audit-skeleton-row" key={item}>
          <span className="skeleton-audit-mark" />
          <SkeletonLine className="skeleton-subtitle" />
        </div>
      ))}
    </div>
  );
}

export function RenderWakeBanner({
  healthLoading,
}: {
  healthLoading: boolean;
}) {
  const [wakeDelayed, setWakeDelayed] = useState(false);

  useEffect(() => {
    if (!healthLoading) {
      setWakeDelayed(false);
      return;
    }

    const timeoutId = window.setTimeout(() => setWakeDelayed(true), 3000);
    return () => window.clearTimeout(timeoutId);
  }, [healthLoading]);

  if (!healthLoading || !wakeDelayed) return null;

  return (
    <div className="render-wake-banner" role="status" aria-live="polite">
      <span className="health-dot is-waking" aria-hidden="true" />
      Waking backend...
    </div>
  );
}
