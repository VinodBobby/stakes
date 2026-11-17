"use client";

import { useState, type FormEvent } from "react";
import {
  CreateStrategyRequestSchema,
  type CreateStrategyRequest,
  type StrategyPolicy,
  type StrategyVersion,
  type UpdateStrategyDraftRequest,
} from "@stakes/contracts";

type Props = {
  policy: StrategyPolicy;
  strategy: StrategyVersion;
  onSave: (
    id: string,
    accountId: string,
    request: UpdateStrategyDraftRequest,
  ) => Promise<void>;
  onClose: () => void;
};

function initialDraft(
  policy: StrategyPolicy,
  strategy: StrategyVersion,
): CreateStrategyRequest {
  if (policy.draftRequest) return policy.draftRequest;
  // ponytail: older policies lack original inputs; reconstruct the current effective values.
  const common = {
    name: policy.name,
    aiGenerated: false,
    cashBufferPct: strategy.cashBufferPct,
    rebalanceDriftThresholdPct:
      policy.executionRules.rebalance.driftThresholdPct ?? 5,
    thesis: policy.thesis,
    cadence: policy.cadence,
    reviewDate: policy.reviewDate,
    targetUnit: policy.target.unit,
    targetValue: policy.target.value,
    targetRangeMin: policy.target.rangeMin,
    targetRangeMax: policy.target.rangeMax,
    sentimentTriggers: policy.triggers.sentiment,
    conditionTriggers: policy.triggers.conditions,
    exitPlan: policy.exitPlan,
  };
  if (strategy.strategyType === "single_stock_vs_cash") {
    return {
      ...common,
      symbol: policy.symbols[0],
      maxStockAllocationPct: strategy.maxStockAllocationPct,
      entryMovingAverageDays:
        policy.executionRules.entry?.movingAverageDays ?? 50,
      exitMovingAverageDays:
        policy.executionRules.exit?.movingAverageDays ?? 50,
      positionSizePct: policy.positionSizePct,
    };
  }
  const first = policy.positionSizeBySymbol[policy.symbols[0]];
  const second = policy.positionSizeBySymbol[policy.symbols[1]];
  return {
    ...common,
    symbols: [policy.symbols[0], policy.symbols[1]],
    targetStockAllocationsPct: [first, second],
    targetCashAllocationPct: 100 - first - second,
    relativeStrengthLookbackDays:
      policy.executionRules.switch?.lookbackDays ?? 63,
    cashDefenseMovingAverageDays:
      policy.executionRules.cashDefense?.movingAverageDays ?? 100,
  };
}

export function StrategyDraftEditor({
  policy,
  strategy,
  onSave,
  onClose,
}: Props) {
  const [draft] = useState(() => initialDraft(policy, strategy));
  const [expectedPolicyVersion] = useState(policy.policyVersion);
  const [values, setValues] = useState<Record<string, string>>(() => ({
    name: draft.name,
    symbol: "symbol" in draft ? draft.symbol : draft.symbols[0],
    secondSymbol: "symbols" in draft ? draft.symbols[1] : "",
    cashBufferPct: String(draft.cashBufferPct),
    maxStockAllocationPct:
      "maxStockAllocationPct" in draft
        ? String(draft.maxStockAllocationPct)
        : "",
    positionSizePct:
      "positionSizePct" in draft && draft.positionSizePct != null
        ? String(draft.positionSizePct)
        : "",
    primaryAllocation:
      "targetStockAllocationsPct" in draft
        ? String(draft.targetStockAllocationsPct[0])
        : "",
    secondaryAllocation:
      "targetStockAllocationsPct" in draft
        ? String(draft.targetStockAllocationsPct[1])
        : "",
    cashAllocation:
      "targetCashAllocationPct" in draft
        ? String(draft.targetCashAllocationPct)
        : "",
    entryDays:
      "entryMovingAverageDays" in draft
        ? String(draft.entryMovingAverageDays)
        : "",
    exitDays:
      "exitMovingAverageDays" in draft
        ? String(draft.exitMovingAverageDays)
        : "",
    lookbackDays:
      "relativeStrengthLookbackDays" in draft
        ? String(draft.relativeStrengthLookbackDays)
        : "",
    defenseDays:
      "cashDefenseMovingAverageDays" in draft
        ? String(draft.cashDefenseMovingAverageDays)
        : "",
    drift: String(draft.rebalanceDriftThresholdPct),
    thesis: draft.thesis,
    cadence: draft.cadence,
    reviewDate: draft.reviewDate ?? "",
    targetUnit: draft.targetUnit,
    targetValue: draft.targetValue == null ? "" : String(draft.targetValue),
    targetRangeMin:
      draft.targetRangeMin == null ? "" : String(draft.targetRangeMin),
    targetRangeMax:
      draft.targetRangeMax == null ? "" : String(draft.targetRangeMax),
    sentiment: draft.sentimentTriggers.join(", "),
    conditions: draft.conditionTriggers.join(", "),
    exitPlan: draft.exitPlan.join(", "),
  }));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const update = (key: string, value: string) =>
    setValues((current) => ({ ...current, [key]: value }));
  const number = (key: string) =>
    values[key].trim() === "" ? Number.NaN : Number(values[key]);
  const optionalNumber = (key: string) =>
    values[key].trim() === "" ? null : number(key);
  const list = (key: string) =>
    values[key]
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const common = {
      name: values.name.trim(),
      aiGenerated: false,
      cashBufferPct: number("cashBufferPct"),
      rebalanceDriftThresholdPct: number("drift"),
      thesis: values.thesis.trim(),
      cadence: values.cadence,
      reviewDate: values.reviewDate || null,
      targetUnit: values.targetUnit,
      targetValue: optionalNumber("targetValue"),
      targetRangeMin: optionalNumber("targetRangeMin"),
      targetRangeMax: optionalNumber("targetRangeMax"),
      sentimentTriggers: list("sentiment"),
      conditionTriggers: list("conditions"),
      exitPlan: list("exitPlan"),
    };
    const input =
      strategy.strategyType === "single_stock_vs_cash"
        ? {
            ...common,
            symbol: values.symbol.trim().toUpperCase(),
            maxStockAllocationPct: number("maxStockAllocationPct"),
            positionSizePct: optionalNumber("positionSizePct"),
            entryMovingAverageDays: number("entryDays"),
            exitMovingAverageDays: number("exitDays"),
          }
        : {
            ...common,
            symbols: [
              values.symbol.trim().toUpperCase(),
              values.secondSymbol.trim().toUpperCase(),
            ],
            targetStockAllocationsPct: [
              number("primaryAllocation"),
              number("secondaryAllocation"),
            ],
            targetCashAllocationPct: number("cashAllocation"),
            relativeStrengthLookbackDays: number("lookbackDays"),
            cashDefenseMovingAverageDays: number("defenseDays"),
          };
    const parsed = CreateStrategyRequestSchema.safeParse(input);
    if (!parsed.success) {
      const issue = parsed.error.issues[0];
      setError(`${issue.path.join(".") || "Draft"}: ${issue.message}`);
      return;
    }
    setSaving(true);
    setError("");
    try {
      await onSave(policy.strategyId, policy.platformAccountId, {
        expectedPolicyVersion,
        strategy: parsed.data,
      });
      onClose();
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Unable to save draft.";
      setError(
        message === "STRATEGY_DRAFT_CONFLICT"
          ? "This draft changed while you were editing. Reopen it to load the latest version."
          : message === "STRATEGY_NOT_DRAFT"
            ? "This strategy is no longer a draft. Reopen it to see its current status."
            : message,
      );
    } finally {
      setSaving(false);
    }
  }

  const textField = (
    key: string,
    label: string,
    type = "text",
    required = false,
  ) => (
    <label key={key}>
      <span>{label}</span>
      <input
        type={type}
        step={type === "number" ? "any" : undefined}
        required={required}
        value={values[key]}
        onChange={(event) => update(key, event.target.value)}
      />
    </label>
  );
  return (
    <form className="strategy-policy-editor" onSubmit={submit}>
      <h4>Edit strategy draft</h4>
      {!policy.draftRequest && (
        <p className="body-copy">
          This older draft has no saved intake. Fields start with its current
          policy values; review them before saving.
        </p>
      )}
      <p className="body-copy">
        Saving creates an audited version and keeps the original author. Account
        risk limits still apply.
      </p>
      <div className="form-grid strategy-policy-editor-grid">
        {textField("name", "Name", "text", true)}
        {textField("symbol", "Stock symbol", "text", true)}
        {strategy.strategyType === "two_stock_relative_strength_vs_cash" &&
          textField("secondSymbol", "Second stock symbol", "text", true)}
        {textField("cashBufferPct", "Cash buffer %", "number", true)}
        {strategy.strategyType === "single_stock_vs_cash" ? (
          <>
            {textField(
              "maxStockAllocationPct",
              "Maximum stock allocation %",
              "number",
              true,
            )}
            {textField(
              "positionSizePct",
              "Position size % (optional)",
              "number",
            )}
            {textField(
              "entryDays",
              "Entry moving average days",
              "number",
              true,
            )}
            {textField("exitDays", "Exit moving average days", "number", true)}
          </>
        ) : (
          <>
            {textField(
              "primaryAllocation",
              "Primary allocation %",
              "number",
              true,
            )}
            {textField(
              "secondaryAllocation",
              "Secondary allocation %",
              "number",
              true,
            )}
            {textField("cashAllocation", "Cash allocation %", "number", true)}
            {textField(
              "lookbackDays",
              "Relative strength lookback days",
              "number",
              true,
            )}
            {textField(
              "defenseDays",
              "Cash defense moving average days",
              "number",
              true,
            )}
          </>
        )}
        {textField("drift", "Rebalance drift %", "number", true)}
        {textField("thesis", "Thesis", "text", true)}
        <label>
          <span>Cadence</span>
          <select
            value={values.cadence}
            onChange={(e) => update("cadence", e.target.value)}
          >
            <option value="long_term">Long term</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
          </select>
        </label>
        {textField("reviewDate", "Review date", "date")}
        <label>
          <span>Target unit</span>
          <select
            value={values.targetUnit}
            onChange={(e) => update("targetUnit", e.target.value)}
          >
            <option value="price">Price</option>
            <option value="portfolio_value">Portfolio value</option>
          </select>
        </label>
        {textField("targetValue", "Target value (optional)", "number")}
        {textField("targetRangeMin", "Target minimum (optional)", "number")}
        {textField("targetRangeMax", "Target maximum (optional)", "number")}
        {textField("sentiment", "Sentiment triggers (comma-separated)")}
        {textField("conditions", "Condition triggers (comma-separated)")}
        {textField("exitPlan", "Exit plan")}
      </div>
      <p className="body-copy">
        Use either one target value or a minimum and maximum range.
      </p>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <div className="action-row">
        <button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save draft"}
        </button>
        <button type="button" disabled={saving} onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  );
}
