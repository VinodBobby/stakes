"use client";

import { useMemo, useState, type CSSProperties } from "react";

export type WorkflowReadinessStepperItem<TTarget extends string = string> = {
  id: string;
  label: string;
  description: string;
  status: "complete" | "blocked" | "error" | "pending";
  statusLabel: string;
  targetScreen: TTarget;
  actionLabel: string;
};

type WorkflowReadinessStepperProps<TTarget extends string> = {
  items: WorkflowReadinessStepperItem<TTarget>[];
  onNavigate: (target: TTarget) => void;
  isLoading?: boolean;
};

type WorkflowStepperStyle = CSSProperties & {
  "--workflow-step-count": number;
};

export function WorkflowReadinessStepper<TTarget extends string>({
  items,
  onNavigate,
  isLoading = false,
}: WorkflowReadinessStepperProps<TTarget>) {
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const selectedItem = isLoading
    ? undefined
    : items.find((item) => item.id === selectedItemId);
  const stepperStyle = useMemo<WorkflowStepperStyle>(
    () => ({ "--workflow-step-count": Math.max(items.length, 1) }),
    [items.length],
  );

  return (
    <>
      <ol
        aria-busy={isLoading}
        className={`workflow-stepper${isLoading ? " is-loading" : ""}`}
        style={stepperStyle}
      >
        {items.map((item) => (
          <li
            className={`workflow-step ${item.status}${
              item.id === selectedItemId ? " is-selected" : ""
            }`}
            key={item.id}
          >
            <button
              aria-label={
                isLoading
                  ? `${item.label}: loading.`
                  : `${item.label}: ${item.statusLabel}. ${item.description}`
              }
              aria-expanded={!isLoading && item.id === selectedItemId}
              disabled={isLoading}
              onClick={() =>
                setSelectedItemId((currentId) =>
                  currentId === item.id ? null : item.id,
                )
              }
              title={
                isLoading
                  ? `${item.label}: loading`
                  : `${item.label}: ${item.statusLabel}`
              }
              type="button"
            >
              <span className="workflow-step-icon" aria-hidden="true">
                {isLoading ? (
                  <span className="workflow-step-loading-dot" />
                ) : (
                  <WorkflowStepIcon id={item.id} status={item.status} />
                )}
              </span>
              <span className="workflow-step-copy">
                <strong>{getWorkflowStepDisplayLabel(item)}</strong>
              </span>
            </button>
          </li>
        ))}
      </ol>
      {selectedItem && (
        <div className={`workflow-step-detail ${selectedItem.status}`}>
          <div className="workflow-step-detail-copy">
            <span>Stage message</span>
            <strong>{selectedItem.label}</strong>
            <p>{selectedItem.description}</p>
          </div>
          <div className="workflow-step-detail-status">
            <span>{selectedItem.statusLabel}</span>
            <button
              onClick={() => onNavigate(selectedItem.targetScreen)}
              type="button"
            >
              {selectedItem.actionLabel}
            </button>
          </div>
        </div>
      )}
    </>
  );
}

function getWorkflowStepDisplayLabel(
  item: WorkflowReadinessStepperItem<string>,
) {
  const labelById: Record<string, string> = {
    account: "Account",
    "broker-route": "Broker",
    "broker-validation": "Validate",
    balances: "Balances",
    strategy: "Strategy",
    backtest: "Backtest",
    confidence: "Confidence",
    risk: "Risk",
    preview: "Preview",
    orders: "Order",
  };

  return labelById[item.id] ?? item.label;
}

function WorkflowStepIcon({
  id,
  status,
}: {
  id: string;
  status: WorkflowReadinessStepperItem["status"];
}) {
  if (status === "complete") {
    return (
      <svg viewBox="0 0 24 24" role="img">
        <path d="M9.2 16.6 4.8 12.2l1.4-1.4 3.8 3.8 7.8-8 1.4 1.4-9.2 9.6z" />
      </svg>
    );
  }

  if (status === "blocked") {
    return (
      <svg viewBox="0 0 24 24" role="img">
        <path d="M11 6h2v8h-2V6zm0 10h2v2h-2v-2z" />
      </svg>
    );
  }

  if (status === "error") {
    return (
      <svg viewBox="0 0 24 24" role="img">
        <path d="m6.4 5 5.6 5.6L17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19 5 17.6l5.6-5.6L5 6.4 6.4 5z" />
      </svg>
    );
  }

  const pathById: Record<string, string> = {
    account:
      "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm-7 8a7 7 0 0 1 14 0H5z",
    "broker-route":
      "M7 7h5v2H7a3 3 0 0 0 0 6h5v2H7A5 5 0 0 1 7 7zm5 4h6v2h-6v-2zm0 4h5a3 3 0 0 0 0-6h-5V7h5a5 5 0 0 1 0 10h-5v-2z",
    "broker-validation":
      "M12 3 19 6v5c0 4.4-2.8 7.4-7 9-4.2-1.6-7-4.6-7-9V6l7-3zm0 3.2L7 8.3V11c0 3 1.6 5.2 5 6.7 3.4-1.5 5-3.7 5-6.7V8.3l-5-2.1z",
    balances:
      "M5 19V9h3v10H5zm5 0V5h3v14h-3zm5 0v-7h3v7h-3z",
    strategy:
      "M6 9a3 3 0 1 1 2.8-4H15a3 3 0 1 1 0 2H8.8A3 3 0 0 1 6 9zm0 10a3 3 0 1 1 2.8-4H15a3 3 0 1 1 0 2H8.8A3 3 0 0 1 6 19z",
    backtest:
      "M4 18h16v2H4V4h2v11.2l4-4 3 3L19 8l1.4 1.4-7.4 7.4-3-3-4 4V18z",
    confidence:
      "m12 4 2.2 4.6 5 .7-3.6 3.6.9 5-4.5-2.4L7.5 18l.9-5-3.6-3.6 5-.7L12 4z",
    risk:
      "M12 3 19 6v5c0 4.4-2.8 7.4-7 9-4.2-1.6-7-4.6-7-9V6l7-3zm-1 5v5h2V8h-2zm0 7v2h2v-2h-2z",
    preview:
      "M6 3h9l3 3v15H6V3zm8 2H8v16h8V8h-2V5zm-4 7h4v2h-4v-2zm0 4h4v2h-4v-2z",
    orders:
      "M5 4h14v17l-2-1-2 1-2-1-2 1-2-1-2 1-2-1V4zm3 5h8V7H8v2zm0 4h8v-2H8v2zm0 4h5v-2H8v2z",
  };

  return (
    <svg viewBox="0 0 24 24" role="img">
      <path d={pathById[id] ?? pathById.account} />
    </svg>
  );
}
