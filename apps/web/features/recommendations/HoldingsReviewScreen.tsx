import type { RepositionProposal, RepositionPaperPreview } from "@stakes/contracts";
import { useState } from "react";
import { stakesApi } from "../../lib/api.ts";

type HoldingsReviewScreenProps = {
  proposals: RepositionProposal[];
  loading: boolean;
  accountId: string;
  token?: string | null;
};

const formatCurrency = (value: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value);

const formatPercent = (value: number, decimals = 1) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: decimals,
    minimumFractionDigits: decimals,
  }).format(value)}%`;

const formatDate = (value: string) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const dateValue = match
    ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    : new Date(value);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(dateValue);
};

function StatusChip({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "good" | "warn";
}) {
  return (
    <span className={`status-chip ${tone}`}>
      <span aria-hidden="true" className="status-chip-dot" />
      {label}
    </span>
  );
}

function EmptyState({ label }: { label: string }) {
  return <div className="empty-state">{label}</div>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function getStateTone(state: string): "neutral" | "good" | "warn" {
  switch (state) {
    case "HOLD":
      return "good";
    case "ADD":
      return "good";
    case "RAISE_STOP":
      return "neutral";
    case "TRIM":
      return "warn";
    case "EXIT":
      return "warn";
    default:
      return "neutral";
  }
}

function getTaxGateLabel(proposal: RepositionProposal): string {
  if (!proposal.taxGate) {
    return "N/A";
  }
  if (proposal.taxGate.status === "complete") {
    return "clear";
  }
  if (proposal.taxGate.status === "conditional") {
    return "conditional";
  }
  return proposal.taxGate.status;
}

function getTaxGateTone(proposal: RepositionProposal): "neutral" | "good" | "warn" {
  if (!proposal.taxGate) {
    return "neutral";
  }
  if (proposal.taxGate.status === "complete") {
    return "good";
  }
  return "warn";
}

export function HoldingsReviewScreen({
  proposals,
  loading,
  accountId,
  token,
}: HoldingsReviewScreenProps) {
  const [previewState, setPreviewState] = useState<
    Record<
      string,
      | { status: "idle" }
      | { status: "loading" }
      | { status: "success"; data: RepositionPaperPreview }
      | { status: "error"; error: string }
    >
  >({});

  const handlePreview = async (proposalId: string) => {
    setPreviewState((prev) => ({ ...prev, [proposalId]: { status: "loading" } }));
    try {
      const preview = await stakesApi.repositionProposalPaperPreview(
        accountId,
        proposalId,
        token,
      );
      setPreviewState((prev) => ({
        ...prev,
        [proposalId]: { status: "success", data: preview },
      }));
    } catch (error) {
      setPreviewState((prev) => ({
        ...prev,
        [proposalId]: {
          status: "error",
          error: error instanceof Error ? error.message : "Failed to load preview",
        },
      }));
    }
  };

  if (loading) {
    return (
      <div className="stack">
        <EmptyState label="Loading holdings review..." />
      </div>
    );
  }

  if (proposals.length === 0) {
    return (
      <div className="stack">
        <EmptyState label="No holdings review proposals available. Connect an account and run a holdings review to see recommendations." />
      </div>
    );
  }

  const exitCount = proposals.filter((p) => p.state === "EXIT").length;
  const trimCount = proposals.filter((p) => p.state === "TRIM").length;
  const holdCount = proposals.filter((p) => p.state === "HOLD").length;
  const addCount = proposals.filter((p) => p.state === "ADD").length;
  const raiseStopCount = proposals.filter((p) => p.state === "RAISE_STOP").length;

  const sessionDate = proposals[0]?.sessionDate;

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>Holdings Review{sessionDate ? ` — ${formatDate(sessionDate)}` : ""}</h2>
            <p className="body-copy">
              Current state, target weight, bands, proposed action, trailing stop, and tax gate result per holding.
            </p>
          </div>
          <span className="step-indicator">{proposals.length} holdings</span>
        </div>
        <div className="summary-grid">
          <Metric label="Exit" value={String(exitCount)} />
          <Metric label="Trim" value={String(trimCount)} />
          <Metric label="Hold" value={String(holdCount)} />
          <Metric label="Add" value={String(addCount)} />
          <Metric label="Raise stop" value={String(raiseStopCount)} />
        </div>
      </section>

      <section className="surface">
        <h3>Proposals</h3>
        {proposals.map((proposal) => {
          const hasActionableQuantity =
            proposal.proposedAction.action !== "none" &&
            proposal.proposedAction.quantityEstimate !== null &&
            proposal.proposedAction.quantityEstimate !== undefined &&
            proposal.proposedAction.quantityEstimate > 0;
          const currentPreview = previewState[proposal.proposalId];

          return (
            <div key={proposal.proposalId} className="stack" style={{ marginBottom: "2rem" }}>
              <div className="summary-grid">
                <Metric label="Symbol" value={proposal.symbol} />
                <Metric
                  label="State"
                  value={
                    <StatusChip
                      label={proposal.state}
                      tone={getStateTone(proposal.state)}
                    /> as unknown as string
                  }
                />
                <Metric label="Weight" value={formatPercent(proposal.currentWeight)} />
                <Metric
                  label="Target"
                  value={
                    proposal.targetWeight !== null
                      ? formatPercent(proposal.targetWeight)
                      : "—"
                  }
                />
                <Metric
                  label="Band"
                  value={
                    proposal.bandLow !== null && proposal.bandHigh !== null
                      ? `${formatPercent(proposal.bandLow, 0)}–${formatPercent(proposal.bandHigh, 0)}`
                      : "—"
                  }
                />
                <Metric
                  label="Action"
                  value={
                    proposal.proposedAction.action === "none"
                      ? "—"
                      : `${proposal.proposedAction.action} ${proposal.proposedAction.quantityEstimate ?? 0} shares (est)`
                  }
                />
                <Metric
                  label="Stop"
                  value={
                    proposal.trailingStop !== null
                      ? formatCurrency(proposal.trailingStop)
                      : "—"
                  }
                />
                <Metric
                  label="Tax gate"
                  value={
                    <StatusChip
                      label={getTaxGateLabel(proposal)}
                      tone={getTaxGateTone(proposal)}
                    /> as unknown as string
                  }
                />
              </div>

              {hasActionableQuantity && (
                <div style={{ marginTop: "1rem" }}>
                  <button
                    onClick={() => handlePreview(proposal.proposalId)}
                    disabled={currentPreview?.status === "loading"}
                    style={{
                      padding: "0.5rem 1rem",
                      fontSize: "0.875rem",
                      cursor: currentPreview?.status === "loading" ? "wait" : "pointer",
                    }}
                  >
                    {currentPreview?.status === "loading"
                      ? "Loading preview..."
                      : "Create paper preview"}
                  </button>

                  {currentPreview?.status === "success" && (
                    <div
                      className="surface"
                      style={{ marginTop: "1rem", padding: "1rem" }}
                    >
                      <h4>Paper Preview</h4>
                      <div className="summary-grid">
                        <Metric
                          label="Side"
                          value={currentPreview.data.preview.side ?? "—"}
                        />
                        <Metric
                          label="Symbol"
                          value={currentPreview.data.preview.symbol}
                        />
                        <Metric
                          label="Status"
                          value={currentPreview.data.preview.status}
                        />
                        <Metric
                          label="Tax gate"
                          value={currentPreview.data.taxGateStatus}
                        />
                      </div>
                      {currentPreview.data.warnings.length > 0 && (
                        <div style={{ marginTop: "1rem" }}>
                          <strong>Warnings:</strong>
                          <ul>
                            {currentPreview.data.warnings.map((warn, idx) => (
                              <li key={idx}>{warn}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}

                  {currentPreview?.status === "error" && (
                    <div
                      className="surface"
                      style={{
                        marginTop: "1rem",
                        padding: "1rem",
                        borderLeft: "3px solid var(--error)",
                      }}
                    >
                      <strong>Error:</strong> {currentPreview.error}
                      <button
                        onClick={() => handlePreview(proposal.proposalId)}
                        style={{ marginLeft: "1rem" }}
                      >
                        Retry
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </section>

      <section className="surface">
        <h3>Important Notice</h3>
        <div className="body-copy">
          <p>
            Holdings review proposals are decision support only. They do not guarantee returns or
            constitute personalized financial advice.
          </p>
          <p>
            Tax gate results labeled "conditional" indicate missing lot or activity data. Verify tax
            implications with your tax advisor before executing any sale.
          </p>
          <p>
            Exit and trim proposals require explicit approval through the existing order preview flow.
            No order is created or submitted automatically.
          </p>
        </div>
      </section>
    </div>
  );
}
