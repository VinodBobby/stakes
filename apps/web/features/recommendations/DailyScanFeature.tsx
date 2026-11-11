"use client";

import { useEffect, useState } from "react";
import type { ScanRun } from "@stakes/contracts";
import { DailyScanScreen } from "./DailyScanScreen";
import { recommendationsService } from "./recommendationsService";

type DailyScanFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function DailyScanFeature({ accountId, token }: DailyScanFeatureProps) {
  const [scan, setScan] = useState<ScanRun | null>(null);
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
        // Load all scans and show the most recent one
        const data = await recommendationsService.loadScans(accountId, token);
        if (!cancelled) {
          setScan(data.length > 0 ? data[0] : null);
          setLoading(false);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load scans");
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
          <strong>Error loading scans:</strong> {error}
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

  return <DailyScanScreen scan={scan} loading={loading} />;
}
