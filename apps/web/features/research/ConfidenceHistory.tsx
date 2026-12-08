"use client";

import { useEffect, useState } from "react";
import type { StrategyEvidenceAssessment } from "@stakes/contracts";
import { stakesApi } from "../../lib/api";
import { formatTimestamp } from "../recommendations/recommendationPresentation";

type HistoryState = {
  accountId: string;
  strategyId: string;
  token: string | null | undefined;
  refreshKey: string;
  status: "loading" | "ready" | "error";
  assessments: StrategyEvidenceAssessment[];
};

export function ConfidenceHistory({
  accountId,
  strategyId,
  strategyVersionId,
  token,
  refreshKey,
  compact = false,
}: {
  accountId: string;
  strategyId: string;
  strategyVersionId: string;
  token?: string | null;
  refreshKey: string;
  compact?: boolean;
}) {
  const [state, setState] = useState<HistoryState>();
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState({
      accountId,
      strategyId,
      token,
      refreshKey,
      status: "loading",
      assessments: [],
    });
    stakesApi.strategyConfidenceHistory(accountId, strategyId, token).then(
      (assessments) => {
        if (!cancelled) {
          const matchesScope = assessments.every(
            (item) =>
              item.platformAccountId === accountId &&
              item.strategyId === strategyId,
          );
          setState({
            accountId,
            strategyId,
            token,
            refreshKey,
            status: matchesScope ? "ready" : "error",
            assessments: matchesScope ? assessments : [],
          });
        }
      },
      () => {
        if (!cancelled) {
          setState({
            accountId,
            strategyId,
            token,
            refreshKey,
            status: "error",
            assessments: [],
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [accountId, strategyId, token, refreshKey, attempt]);

  if (
    !state ||
    state.accountId !== accountId ||
    state.strategyId !== strategyId ||
    state.token !== token ||
    state.refreshKey !== refreshKey ||
    state.status === "loading"
  ) {
    return (
      <div className="empty-state" role="status">
        Loading confidence history…
      </div>
    );
  }
  if (state.status === "error") {
    return (
      <div className="empty-state error-message" role="alert">
        <p>Unable to load confidence history.</p>
        <button type="button" onClick={() => setAttempt((value) => value + 1)}>
          Retry
        </button>
      </div>
    );
  }

  const current = state.assessments.filter(
    (item) => item.strategyVersionId === strategyVersionId,
  );
  if (compact) {
    const latest = current.at(-1);
    return latest ? (
      <div className="empty-state">
        <strong>Investment score unavailable</strong>
        <p>
          {latest.status === "expired"
            ? "The latest backtest evidence is no longer available."
            : `Backtest evidence recorded · ${latest.sampleSize} bars`}
        </p>
      </div>
    ) : (
      <div className="empty-state">
        No confidence history for this strategy version.
      </div>
    );
  }

  if (state.assessments.length === 0) {
    return (
      <div className="empty-state">
        No confidence history for this strategy.
      </div>
    );
  }

  return (
    <div className="stack">
      <p className="body-copy">
        Investment scores are unavailable. Backtests are hypothetical and do not
        establish future returns.
      </p>
      {current.length === 0 && (
        <p>No confidence history for the current strategy version.</p>
      )}
      {[...state.assessments].reverse().map((item) => (
        <article key={item.confidenceId}>
          <div className="panel-heading">
            <h3>Backtest evidence</h3>
            <span
              className={`status-chip ${item.status === "expired" ? "warn" : "neutral"}`}
            >
              <span className="status-chip-dot" aria-hidden="true" />
              {item.status === "expired" ? "Unavailable" : "Recorded"}
            </span>
          </div>
          <dl className="definition-list">
            <div>
              <dt>Strategy version</dt>
              <dd>{item.strategyVersionId}</dd>
            </div>
            <div>
              <dt>Assessed</dt>
              <dd>{formatTimestamp(item.assessedAt)}</dd>
            </div>
            <div>
              <dt>Sample</dt>
              <dd>{item.sampleSize} bars</dd>
            </div>
            <div>
              <dt>Market data</dt>
              <dd>
                {item.dataFeed ?? "Unknown feed"}, {item.dataAdjustment},{" "}
                {item.dataStartDate} to {item.dataEndDate}
              </dd>
            </div>
            <div>
              <dt>Costs</dt>
              <dd>
                Fees {item.feesPct}%, slippage {item.slippagePct}%
              </dd>
            </div>
            <div>
              <dt>Evidence</dt>
              <dd>
                {item.evidence
                  .map((evidence) => evidence.referenceId ?? evidence.label)
                  .join(", ")}
              </dd>
            </div>
            <div>
              <dt>Missing inputs</dt>
              <dd>{item.missingInputs.join(", ") || "None"}</dd>
            </div>
            <div>
              <dt>Limitations</dt>
              <dd>{item.limitations.join("; ") || "None recorded"}</dd>
            </div>
            <div>
              <dt>Data flags</dt>
              <dd>{item.missingDataFlags.join(", ") || "None"}</dd>
            </div>
          </dl>
        </article>
      ))}
    </div>
  );
}
