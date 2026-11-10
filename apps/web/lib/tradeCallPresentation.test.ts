import assert from "node:assert/strict";
import test from "node:test";
import {
  formatRewardRiskMultiple,
  formatTradeCallRiskReward,
} from "./tradeCallPresentation.ts";

const riskReward = {
  riskPerShare: 2.42,
  rewardToT1: 5.36,
  rewardToT2: 9.1,
  rrToT1: 2.21,
  rrToT2: 3.76,
};

test("risk/reward shows each target multiple", () => {
  assert.equal(
    formatTradeCallRiskReward(riskReward),
    "2.21R to T1, 3.76R to T2",
  );
});

test("risk/reward never renders a null multiple", () => {
  const oneTarget = formatTradeCallRiskReward({
    ...riskReward,
    rewardToT2: null,
    rrToT2: null,
  });
  assert.equal(oneTarget, "2.21R to T1");
  assert.ok(!oneTarget.includes("null"));
  assert.equal(formatTradeCallRiskReward(null), "No risk/reward target");
  assert.equal(formatRewardRiskMultiple(null), null);
  assert.equal(formatRewardRiskMultiple(0), "0R");
});
