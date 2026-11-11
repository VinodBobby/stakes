"use client";

import { useEffect, useState } from "react";
import type { TradePlan, TradePlanEvent } from "@stakes/contracts";
import { PlanDetailScreen } from "./PlanDetailScreen";
import { recommendationsService } from "./recommendationsService";

type PlanDetailFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function PlanDetailFeature({
  accountId,
  token,
}: PlanDetailFeatureProps) {
  const [plan, setPlan] = useState<TradePlan | null>(null);
  const [events, setEvents] = useState<TradePlanEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!accountId) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      try {
        // Load all plans and show the first one
        const plans = await recommendationsService.loadTradePlans(
          accountId,
          {},
          token,
        );
        if (!cancelled && plans.length > 0) {
          const firstPlan = plans[0];
          setPlan(firstPlan);
          const planEvents = await recommendationsService.loadTradePlanEvents(
            accountId,
            firstPlan.id,
            token,
          );
          if (!cancelled) {
            setEvents(planEvents);
          }
        }
        if (!cancelled) {
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : "Failed to load plan",
          );
          setLoading(false);
        }
      }
    }

    load();

    return () => {
      cancelled = true;
    };
  }, [accountId, token]);

  if (error) {
    return (
      <div className="stack">
        <div
          className="surface"
          style={{ padding: "2rem", borderLeft: "3px solid var(--error)" }}
        >
          <strong>Error loading plan:</strong> {error}
          <button
            onClick={() => window.location.reload()}
            style={{ marginLeft: "1rem" }}
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  return <PlanDetailScreen plan={plan} events={events} loading={loading} />;
}
