import type { ReactNode } from "react";
import type { DataLabel, Tone } from "./recommendationPresentation";

const isLocalDemoMode = Boolean(process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN);

export function StatusChip({ label, tone = "neutral" }: { label: string; tone?: Tone }) {
  return (
    <span className={`status-chip ${tone}`}>
      <span aria-hidden="true" className="status-chip-dot" />
      {label}
    </span>
  );
}

export function DataLabelChip({ label }: { label: DataLabel }) {
  return <StatusChip label={label.text} tone={label.tone} />;
}

export function Metric({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export function EmptyState({ label }: { label: string }) {
  return (
    <div className="stack">
      <div className="empty-state">{label}</div>
    </div>
  );
}

export function LoadingState({ label }: { label: string }) {
  return (
    <div className="stack">
      <div aria-busy="true" className="empty-state">
        {label}
      </div>
    </div>
  );
}

export function NoAccountState() {
  return <EmptyState label="Select a platform account to load recommendations." />;
}

export function RequestError({
  title,
  message,
  onRetry,
}: {
  title: string;
  message: string;
  onRetry: () => void;
}) {
  return (
    <div
      className="surface error-message"
      role="alert"
      style={{
        borderLeft: "3px solid var(--danger)",
        background: "var(--danger-bg)",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "1rem",
      }}
    >
      <div>
        <strong>{title}</strong>
        <p className="body-copy">{message}</p>
      </div>
      <button onClick={onRetry} type="button">
        Retry
      </button>
    </div>
  );
}

export function LocalDemoNotice() {
  if (!isLocalDemoMode) {
    return null;
  }
  return (
    <div className="surface" style={{ borderLeft: "3px solid var(--warning)" }}>
      <StatusChip label="Local demo mode" tone="warn" />
      <p className="body-copy">
        This app is signed in with the local demo token. Data on this screen may come
        from local fixtures, not live market or broker data.
      </p>
    </div>
  );
}

export function DecisionSupportNotice({ children }: { children?: ReactNode }) {
  return (
    <p className="body-copy" style={{ color: "var(--muted)" }}>
      Decision support only. Outputs are rule-based estimates from the listed inputs,
      not predictions or personalized financial advice, and returns are not
      guaranteed. {children}
    </p>
  );
}
