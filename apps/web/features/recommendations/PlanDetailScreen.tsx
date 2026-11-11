import type { TradePlan, TradePlanEvent } from "@stakes/contracts";

type PlanDetailScreenProps = {
  plan: TradePlan | null;
  events: TradePlanEvent[];
  loading: boolean;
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

const formatRatio = (value: number) =>
  new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 2,
    minimumFractionDigits: 1,
  }).format(value);

const formatDateTime = (value: string) =>
  new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(value));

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

function Metric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="metric">
      <span>{label}</span>
      {typeof value === "string" ? <strong>{value}</strong> : value}
    </div>
  );
}

function LabeledValue({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "neutral" | "good" | "warn";
}) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.25rem" }}>
      <span style={{ fontSize: "0.875rem", color: "var(--text-muted)" }}>{label}</span>
      <StatusChip label={value} tone={tone} />
    </div>
  );
}

export function PlanDetailScreen({
  plan,
  events,
  loading,
}: PlanDetailScreenProps) {
  if (loading) {
    return (
      <div className="stack">
        <EmptyState label="Loading plan..." />
      </div>
    );
  }

  if (!plan) {
    return (
      <div className="stack">
        <EmptyState label="Plan not found." />
      </div>
    );
  }

  const trigger = plan.trigger as Record<string, unknown>;
  const targets = plan.targets as Array<Record<string, unknown>>;
  const sizeHint = plan.sizeHint as Record<string, unknown>;

  const triggerMet = trigger.met === true;
  const triggerCondition = String(trigger.condition ?? "—");
  const triggerLevel = typeof trigger.level === "number" ? trigger.level : null;

  const rewardRisk =
    typeof sizeHint.reward_risk === "number" ? sizeHint.reward_risk : null;
  const shares = typeof sizeHint.shares === "number" ? sizeHint.shares : null;
  const capitalAtRisk =
    typeof sizeHint.capital_at_risk === "number"
      ? sizeHint.capital_at_risk
      : null;

  const stateTone =
    plan.state === "ARMED"
      ? "good"
      : plan.state === "WAITING"
        ? "neutral"
        : "warn";

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>
              {plan.symbol} — {plan.setupType.replace(/_/g, " ")}
            </h2>
            <p className="body-copy">Plan #{plan.id.slice(0, 8)}</p>
          </div>
          <StatusChip label={plan.state} tone={stateTone} />
        </div>
        <div className="summary-grid">
          <Metric label="Setup" value={plan.setupType.replace(/_/g, " ")} />
          <Metric label="State" value={<StatusChip label={plan.state} tone={stateTone} />} />
          <Metric label="Valid until" value={formatDate(plan.validUntil)} />
          <Metric
            label="Event check"
            value={
              <StatusChip
                label={plan.eventCheck}
                tone={
                  plan.eventCheck === "PASS"
                    ? "good"
                    : plan.eventCheck === "NOT_CONFIGURED"
                      ? "warn"
                      : "warn"
                }
              />
            }
          />
        </div>
      </section>

      <section className="surface">
        <h3>Trigger</h3>
        <div className="summary-grid">
          <Metric
            label="Condition"
            value={triggerCondition}
          />
          <Metric
            label="Level"
            value={triggerLevel !== null ? formatCurrency(triggerLevel) : "—"}
          />
          <Metric
            label="Met"
            value={
              <StatusChip label={triggerMet ? "yes" : "no"} tone={triggerMet ? "good" : "neutral"} />
            }
          />
        </div>
      </section>

      <section className="surface">
        <h3>Entry Zone</h3>
        <div className="summary-grid">
          <Metric label="Low" value={formatCurrency(plan.entryLow)} />
          <Metric label="High" value={formatCurrency(plan.entryHigh)} />
          <Metric
            label="Range"
            value={formatCurrency(plan.entryHigh - plan.entryLow)}
          />
        </div>
      </section>

      <section className="surface">
        <h3>Invalidation</h3>
        <div className="summary-grid">
          <Metric label="Price" value={formatCurrency(plan.invalidationPrice)} />
          <Metric label="Basis" value={plan.invalidationBasis} />
          <Metric
            label="Distance from entry"
            value={formatCurrency(plan.entryLow - plan.invalidationPrice)}
          />
        </div>
      </section>

      {targets.length > 0 && (
        <section className="surface">
          <div className="panel-heading">
            <h3>Targets</h3>
            <span className="step-indicator">{targets.length} levels</span>
          </div>
          <div className="table">
            <div className="table-row table-head">
              <span>Label</span>
              <span>Price</span>
              <span>Basis</span>
            </div>
            {targets.map((target, index) => {
              const targetLabel = (target.label as string | undefined) ?? `T${index + 1}`;
              const targetPrice = target.price as number | undefined;
              const targetBasis = target.basis as string | undefined;
              return (
                <div key={index} className="table-row">
                  <span><strong>{targetLabel}</strong></span>
                  <span>
                    {typeof targetPrice === "number"
                      ? formatCurrency(targetPrice)
                      : "—"}
                  </span>
                  <span>{targetBasis ?? "—"}</span>
                </div>
              );
            })}
          </div>
        </section>
      )}

      <section className="surface">
        <h3>Reward / Risk & Size</h3>
        <div className="summary-grid">
          <Metric
            label="Reward/risk to T1"
            value={rewardRisk !== null ? formatRatio(rewardRisk) : "—"}
          />
          <Metric label="Share hint" value={shares !== null ? String(shares) : "—"} />
          <Metric
            label="Capital at risk"
            value={capitalAtRisk !== null ? formatCurrency(capitalAtRisk) : "—"}
          />
        </div>
        <div className="body-copy" style={{ fontSize: "0.875rem", color: "var(--text-muted)", marginTop: "1rem" }}>
          Size hints are calculated from the top of the entry zone. Actual fills may differ. No
          guarantee of returns.
        </div>
      </section>

      {events.length > 0 && (
        <section className="surface">
          <div className="panel-heading">
            <h3>State History</h3>
            <span className="step-indicator">{events.length} events</span>
          </div>
          <div className="table">
            <div className="table-row table-head">
              <span>From</span>
              <span>To</span>
              <span>Reason</span>
              <span>Price</span>
              <span>Observed</span>
            </div>
            {events.map((event) => (
              <div key={event.id} className="table-row">
                <span>{event.fromState ?? "—"}</span>
                <span>
                  <StatusChip label={event.toState} />
                </span>
                <span>{event.reasonCode.toLowerCase().replace(/_/g, " ")}</span>
                <span>
                  {event.observedPrice !== null
                    ? formatCurrency(event.observedPrice)
                    : "—"}
                </span>
                <span style={{ fontSize: "0.875rem" }}>
                  {formatDateTime(event.observedAt)}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="surface">
        <h3>Metadata</h3>
        <div className="summary-grid">
          <Metric label="Plan ID" value={plan.id.slice(0, 16)} />
          <Metric label="Decision run" value={plan.decisionRunId.slice(0, 16)} />
          <Metric
            label="Scan run"
            value={plan.scanRunId ? plan.scanRunId.slice(0, 16) : "—"}
          />
          <Metric label="Created" value={formatDateTime(plan.createdAt)} />
          <Metric label="Updated" value={formatDateTime(plan.updatedAt)} />
        </div>
      </section>
    </div>
  );
}
