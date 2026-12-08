import type { TradePlan, TradePlanState } from "@stakes/contracts";
import {
  DataLabelChip,
  DecisionSupportNotice,
  EmptyState,
  Metric,
  StatusChip,
} from "./RecommendationStates";
import type { PlanDetail } from "./recommendationsService";
import {
  EMPTY_VALUE,
  confidenceLabelText,
  feedLabel,
  formatMoney,
  formatNumber,
  formatPercent,
  formatSessionDate,
  formatTimestamp,
  humanizeCode,
  planEventReasonLabel,
  isDemoSource,
  riskLabelText,
  sourceLabel,
  tradeCallFeed,
  type Tone,
} from "./recommendationPresentation";

const stateTone = (state: TradePlanState): Tone =>
  state === "ARMED"
    ? "good"
    : state === "WAITING" || state === "CONVERTED"
      ? "neutral"
      : "danger";

export function PlanList({
  plans,
  selectedPlanId,
  onSelect,
}: {
  plans: TradePlan[];
  selectedPlanId: string | null;
  onSelect: (planId: string) => void;
}) {
  return (
    <section className="surface">
      <div className="panel-heading">
        <h3>Trade plans</h3>
        <span className="step-indicator">{plans.length} plans</span>
      </div>
      <div className="table">
        <div className="table-row table-head">
          <span>Symbol</span>
          <span>Setup</span>
          <span>State</span>
          <span>Valid until</span>
          <span>Created</span>
          <span>Detail</span>
        </div>
        {plans.map((plan) => (
          <div className="table-row" key={plan.id}>
            <span>
              <strong>{plan.symbol}</strong>
            </span>
            <span>{humanizeCode(plan.setupType)}</span>
            <span>
              <StatusChip label={plan.state} tone={stateTone(plan.state)} />
            </span>
            <span>{formatSessionDate(plan.validUntil)}</span>
            <span>{formatTimestamp(plan.createdAt)}</span>
            <span>
              <button
                aria-pressed={plan.id === selectedPlanId}
                disabled={plan.id === selectedPlanId}
                onClick={() => onSelect(plan.id)}
                type="button"
              >
                {plan.id === selectedPlanId ? "Showing" : "View plan"}
              </button>
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}

export function PlanDetailScreen({ plan, detail }: { plan: TradePlan; detail: PlanDetail }) {
  const { events, tradeCall } = detail;
  const riskReward = tradeCall.riskReward;
  const sizeHint = plan.sizeHint;
  const hasDemoSources = tradeCall.sources.some(isDemoSource);
  const feed = tradeCallFeed(tradeCall);

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>
              {plan.symbol} {humanizeCode(plan.setupType)} plan
            </h2>
            <p className="body-copy">
              Created {formatTimestamp(plan.createdAt)} from trade call {tradeCall.runId}.
            </p>
          </div>
          <StatusChip label={plan.state} tone={stateTone(plan.state)} />
        </div>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <DataLabelChip label={feedLabel(feed)} />
          {hasDemoSources && feed !== "static" && (
            <StatusChip label="Demo fixture sources" tone="warn" />
          )}
        </div>
        <div className="summary-grid">
          <Metric label="Setup" value={humanizeCode(plan.setupType)} />
          <Metric label="Valid until" value={formatSessionDate(plan.validUntil)} />
          <Metric label="Event check" value={humanizeCode(plan.eventCheck)} />
          <Metric label="Confidence" value={confidenceLabelText(tradeCall.confidenceLabel)} />
          <Metric label="Risk" value={riskLabelText(tradeCall.riskLabel)} />
          <Metric label="Data as of" value={formatTimestamp(tradeCall.asOf)} />
        </div>
        {tradeCall.confidenceCap && (
          <p className="body-copy">
            Confidence capped at {tradeCall.confidenceCap.label}:{" "}
            {tradeCall.confidenceCap.reasonCodes.map(humanizeCode).join(", ") || EMPTY_VALUE}.
          </p>
        )}
      </section>

      <section className="surface">
        <h3>Trigger</h3>
        <p className="body-copy">{plan.trigger.condition}</p>
        <div className="summary-grid">
          <Metric label="Trigger level" value={formatMoney(plan.trigger.level)} />
          <Metric label="Observed close" value={formatMoney(plan.trigger.observedClose)} />
          <Metric label="Session" value={formatSessionDate(plan.trigger.sessionDate)} />
          <Metric label="Met" value={plan.trigger.met ? "yes" : "no"} />
        </div>
      </section>

      <section className="surface">
        <h3>Entry zone and invalidation</h3>
        <div className="summary-grid">
          <Metric label="Entry low" value={formatMoney(plan.entryLow)} />
          <Metric label="Entry high" value={formatMoney(plan.entryHigh)} />
          <Metric label="Invalidation" value={formatMoney(plan.invalidationPrice)} />
          <Metric label="Invalidation basis" value={humanizeCode(plan.invalidationBasis)} />
        </div>
      </section>

      <section className="surface">
        <h3>Targets</h3>
        {plan.targets.length === 0 ? (
          <EmptyState label="This plan has no targets." />
        ) : (
          <div className="table">
            <div className="table-row table-head">
              <span>Target</span>
              <span>Price</span>
              <span>Basis</span>
              <span>Move from entry</span>
            </div>
            {plan.targets.map((target) => (
              <div className="table-row" key={target.label}>
                <span>
                  <strong>{target.label}</strong>
                </span>
                <span>{formatMoney(target.price)}</span>
                <span>{humanizeCode(target.basis)}</span>
                <span>{formatPercent(target.expectedGainPct, 2)}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <h3>Reward and risk</h3>
        {riskReward === null ? (
          <EmptyState label="Reward and risk were not computed for this trade call." />
        ) : (
          <>
            <div className="summary-grid">
              <Metric label="Reward/risk to T1" value={formatNumber(riskReward.rrToT1)} />
              <Metric label="Reward/risk to T2" value={formatNumber(riskReward.rrToT2)} />
              <Metric label="Entry price used" value={formatMoney(riskReward.entryPrice)} />
              <Metric label="Invalidation used" value={formatMoney(riskReward.invalidationPrice)} />
              <Metric label="Risk per share" value={formatMoney(riskReward.riskPerShare)} />
              <Metric label="Reward to T1" value={formatMoney(riskReward.rewardToT1)} />
            </div>
            <p className="body-copy" style={{ color: "var(--muted)" }}>
              Ratios use the prices shown. Actual fills can differ.
            </p>
          </>
        )}
      </section>

      <section className="surface">
        <h3>Size hint and caps</h3>
        <div className="summary-grid">
          <Metric label="Share hint" value={formatNumber(sizeHint.shares, 0)} />
          <Metric label="Risk-based shares" value={formatNumber(sizeHint.riskBasedShares, 0)} />
          <Metric label="Position value" value={formatMoney(sizeHint.positionValue)} />
          <Metric label="Share of equity" value={formatPercent(sizeHint.positionPctOfEquity, 2)} />
          <Metric label="Risk budget" value={formatMoney(sizeHint.riskBudget)} />
          <Metric label="Risk per trade" value={formatPercent(sizeHint.riskPerTradePct, 2)} />
          <Metric
            label="Regime multiplier"
            value={`${humanizeCode(sizeHint.regime)} x${formatNumber(sizeHint.regimeSizeMultiplier)}`}
          />
        </div>
        <div className="table">
          <div className="table-row table-head">
            <span>Cap</span>
            <span>Status</span>
            <span>Limit</span>
            <span>Max shares</span>
            <span>Applied</span>
          </div>
          {sizeHint.caps.map((cap) => (
            <div className="table-row" key={cap.name}>
              <span>{humanizeCode(cap.name)}</span>
              <span>{humanizeCode(cap.status)}</span>
              <span>{formatPercent(cap.limitPct)}</span>
              <span>{formatNumber(cap.maxShares, 0)}</span>
              <span>{cap.applied ? "yes" : "no"}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <h3>Event check</h3>
        <div className="summary-grid">
          <Metric label="Status" value={humanizeCode(plan.eventCheck)} />
          <Metric label="Source" value={tradeCall.eventCheck?.source ?? "not configured"} />
          <Metric
            label="Earnings dates in window"
            value={
              tradeCall.eventCheck?.earningsDatesInWindow.map(formatSessionDate).join(", ") ||
              "none reported"
            }
          />
        </div>
      </section>

      <section className="surface">
        <div className="panel-heading">
          <h3>Role records</h3>
          <span className="step-indicator">{tradeCall.agentOutputs.length} roles</span>
        </div>
        {tradeCall.agentOutputs.length === 0 ? (
          <EmptyState label="The trade call recorded no role outputs." />
        ) : (
          <div className="table">
            <div className="table-row table-head">
              <span>Role</span>
              <span>Status</span>
              <span>Confidence</span>
              <span>Missing inputs</span>
              <span>Summary</span>
            </div>
            {tradeCall.agentOutputs.map((record) => (
              <div className="table-row" key={record.role}>
                <span>
                  <strong>{humanizeCode(record.role)}</strong>
                </span>
                <span>
                  <StatusChip
                    label={record.status}
                    tone={record.status === "complete" ? "good" : record.status === "blocked" ? "danger" : "neutral"}
                  />
                </span>
                <span>{record.confidence}</span>
                <span>{record.missingInputs.map(humanizeCode).join(", ") || "none"}</span>
                <span>{record.summary}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <h3>Source trace</h3>
          <span className="step-indicator">{tradeCall.sources.length} sources</span>
        </div>
        {tradeCall.sources.length === 0 ? (
          <EmptyState label="The trade call recorded no sources." />
        ) : (
          <div className="table">
            <div className="table-row table-head">
              <span>Field</span>
              <span>Source</span>
              <span>Provider</span>
              <span>Feed</span>
              <span>Timestamp</span>
            </div>
            {tradeCall.sources.map((source, index) => (
              <div className="table-row" key={`${source.field}-${index}`}>
                <span>{humanizeCode(source.field)}</span>
                <span>{sourceLabel(source)}</span>
                <span>{source.provider ?? EMPTY_VALUE}</span>
                <span>{source.feed ? feedLabel(source.feed).text : EMPTY_VALUE}</span>
                <span>{formatTimestamp(source.timestamp)}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <h3>State history</h3>
          <span className="step-indicator">{events.length} events</span>
        </div>
        {events.length === 0 ? (
          <EmptyState label="No state changes recorded yet." />
        ) : (
          <div className="table">
            <div className="table-row table-head">
              <span>From</span>
              <span>To</span>
              <span>Reason</span>
              <span>Observed price</span>
              <span>Observed</span>
            </div>
            {events.map((event) => (
              <div className="table-row" key={event.id}>
                <span>{event.fromState ?? "new"}</span>
                <span>
                  <StatusChip label={event.toState} tone={stateTone(event.toState)} />
                </span>
                <span>{planEventReasonLabel(event.reasonCode)}</span>
                <span>{formatMoney(event.observedPrice)}</span>
                <span>{formatTimestamp(event.observedAt)}</span>
              </div>
            ))}
          </div>
        )}
        <DecisionSupportNotice>This screen does not create or submit orders.</DecisionSupportNotice>
      </section>
    </div>
  );
}
