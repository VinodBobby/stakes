"use client";

import { useEffect, useState } from "react";
import type { RepositionProposal } from "@stakes/contracts";
import { HoldingsReviewScreen } from "./HoldingsReviewScreen";
import { recommendationsService } from "./recommendationsService";

type HoldingsReviewFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function HoldingsReviewFeature({
  accountId,
  token,
}: HoldingsReviewFeatureProps) {
  const [proposals, setProposals] = useState<RepositionProposal[]>([]);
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
        const data = await recommendationsService.loadRepositionProposals(
          accountId,
          {},
          token,
        );
        if (!cancelled) {
          setProposals(data);
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : "Failed to load proposals",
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
          <strong>Error loading holdings review:</strong> {error}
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

  return (
    <HoldingsReviewScreen
      proposals={proposals}
      loading={loading}
      accountId={accountId}
      token={token}
    />
  );
}
