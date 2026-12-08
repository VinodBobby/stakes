"use client";

import { useState } from "react";
import type { RepositionPaperPreview, RepositionProposal, RepositionState } from "@stakes/contracts";
import type { RequestState } from "../shared/requestState";
import {
  DataLabelChip,
  DecisionSupportNotice,
  Metric,
  RequestError,
  StatusChip,
} from "./RecommendationStates";
import {
  describeProposedAction,
  formatMoney,
  formatPercent,
  formatSessionDate,
  humanizeCode,
  proposalCanPreview,
  requestErrorMessage,
  taxGateLabel,
  type Tone,
} from "./recommendationPresentation";

const STATE_ORDER: RepositionState[] = ["EXIT", "TRIM", "RAISE_STOP", "ADD", "HOLD"];

const stateTone = (state: RepositionState): Tone =>
  state === "EXIT" || state === "TRIM" ? "warn" : state === "HOLD" ? "good" : "neutral";

type HoldingsReviewScreenProps = {
  proposals: RepositionProposal[];
  createPaperPreview: (proposalId: string) => Promise<RepositionPaperPreview>;
};

function PaperPreviewResult({ preview }: { preview: RepositionPaperPreview }) {
  const result = preview.preview;
  return (
    <div className="surface" style={{ borderLeft: "3px solid var(--border)" }}>
      <div className="panel-heading">
        <h4>Paper preview {result.previewId}</h4>
        <StatusChip
          label={`policy ${result.status}`}
          tone={result.status === "approved" ? "good" : "danger"}
        />
      </div>
      <div className="summary-grid">
        <Metric label="Side" value={result.side ?? "no trade"} />
        <Metric label="Estimated notional" value={formatMoney(result.estimatedNotional)} />
        <Metric label="Projected cash" value={formatMoney(result.projectedCashBalance)} />
        <Metric label="Tax gate" value={humanizeCode(preview.taxGateStatus)} />
      </div>
      {result.rejectionReasons.length > 0 && (
        <p className="body-copy">
          Rejected: {result.rejectionReasons.map(humanizeCode).join(", ")}
        </p>
      )}
      {preview.warnings.length > 0 && (
        <p className="body-copy">Warnings: {preview.warnings.map(humanizeCode).join(", ")}</p>
      )}
      <p className="body-copy" style={{ color: "var(--muted)" }}>
        Preview only. Nothing was submitted. Any order still needs explicit approval in the
        paper order flow.
      </p>
    </div>
  );
}

export function HoldingsReviewScreen({ proposals, createPaperPreview }: HoldingsReviewScreenProps) {
  const [previews, setPreviews] = useState<Record<string, RequestState<RepositionPaperPreview>>>({});

  async function handlePreview(proposalId: string) {
    setPreviews((current) => ({ ...current, [proposalId]: { status: "pending", requestId: Date.now() } }));
    try {
      const data = await createPaperPreview(proposalId);
      setPreviews((current) => ({
        ...current,
        [proposalId]: { status: "success", data, completedAt: new Date().toISOString() },
      }));
    } catch (error) {
      setPreviews((current) => ({
        ...current,
        [proposalId]: {
          status: "error",
          error: requestErrorMessage(error),
          completedAt: new Date().toISOString(),
        },
      }));
    }
  }

  const sessionDate = proposals[0]?.sessionDate;
  const sorted = [...proposals].sort(
    (a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || a.symbol.localeCompare(b.symbol),
  );

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>Holdings review for {formatSessionDate(sessionDate)}</h2>
            <p className="body-copy">
              State, target band, trailing stop, proposed action, and tax gate for each holding.
            </p>
          </div>
          <span className="step-indicator">{proposals.length} holdings</span>
        </div>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <DataLabelChip label={{ text: "Feed not reported by holdings review", tone: "warn" }} />
        </div>
        <div className="summary-grid">
          {STATE_ORDER.map((state) => (
            <Metric
              key={state}
              label={humanizeCode(state)}
              value={String(proposals.filter((proposal) => proposal.state === state).length)}
            />
          ))}
        </div>
      </section>

      {sorted.map((proposal) => {
        const preview = previews[proposal.proposalId];
        const taxGate = taxGateLabel(proposal);
        return (
          <section className="surface" key={proposal.proposalId}>
            <div className="panel-heading">
              <h3>{proposal.symbol}</h3>
              <StatusChip label={humanizeCode(proposal.state)} tone={stateTone(proposal.state)} />
            </div>
            <div className="summary-grid">
              <Metric label="Current weight" value={formatPercent(proposal.currentWeight)} />
              <Metric label="Target weight" value={formatPercent(proposal.targetWeight)} />
              <Metric
                label="Band"
                value={
                  proposal.bandLow !== null && proposal.bandHigh !== null
                    ? `${formatPercent(proposal.bandLow)} to ${formatPercent(proposal.bandHigh)}`
                    : "no band set"
                }
              />
              <Metric label="Trailing stop" value={formatMoney(proposal.trailingStop)} />
              <Metric label="Proposed action" value={describeProposedAction(proposal.proposedAction)} />
              <Metric label="Tax gate" value={<StatusChip label={taxGate.text} tone={taxGate.tone} />} />
            </div>
            {proposal.taxGate && proposal.taxGate.missingInputs.length > 0 && (
              <p className="body-copy">
                Tax gate missing inputs: {proposal.taxGate.missingInputs.map(humanizeCode).join(", ")}
              </p>
            )}
            {proposal.missingInputs.length > 0 && (
              <p className="body-copy">
                Missing inputs: {proposal.missingInputs.map(humanizeCode).join(", ")}
              </p>
            )}
            {proposalCanPreview(proposal) && (
              <div>
                <button
                  disabled={preview?.status === "pending"}
                  onClick={() => void handlePreview(proposal.proposalId)}
                  type="button"
                >
                  {preview?.status === "pending" ? "Creating paper preview..." : "Create paper preview"}
                </button>
              </div>
            )}
            {preview?.status === "error" && (
              <RequestError
                title={`Could not create the ${proposal.symbol} paper preview.`}
                message={preview.error}
                onRetry={() => void handlePreview(proposal.proposalId)}
              />
            )}
            {preview?.status === "success" && <PaperPreviewResult preview={preview.data} />}
          </section>
        );
      })}

      <section className="surface">
        <DecisionSupportNotice>
          A conditional tax gate means lot or activity data is missing; review the tax impact
          with a qualified professional before any sale. Trim and exit proposals never create
          orders here.
        </DecisionSupportNotice>
      </section>
    </div>
  );
}
