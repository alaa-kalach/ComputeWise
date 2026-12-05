import { describe, expect, it } from "vitest";

import { decidedText, HISTORY_SIZES } from "./EscalationsSlot";
import { grantText } from "../department/CredentialsSection";

describe("Budget assistant: what a decided item says", () => {
  it("a department heads-up is acknowledged, or resolved on its own", () => {
    expect(decidedText({ kind: "escalate_to_department", status: "approved", result: { acknowledged: true } })).toBe("Acknowledged");
    expect(decidedText({ kind: "escalate_to_department", status: "approved", result: { resolved: true } })).toBe("Resolved");
  });

  it("a proposal keeps approved, rejected and failed", () => {
    expect(decidedText({ kind: "propose_pod_stop", status: "approved", result: null })).toBe("Approved");
    expect(decidedText({ kind: "propose_pod_stop", status: "rejected", result: null })).toBe("Rejected");
    expect(decidedText({ kind: "propose_pod_stop", status: "failed", result: null })).toBe("Approved, but it failed");
  });

  it("the history can show 5, 10 or 25", () => {
    expect([...HISTORY_SIZES]).toEqual([5, 10, 25]);
  });
});

describe("Department accounts: a grant's ceiling line", () => {
  it("shows the monthly ceiling and how much of it is used", () => {
    expect(grantText({ ceiling_usd: "150.0000", spent_this_month_usd: "12.3000" })).toBe("Ceiling $150.00 a month · $12.30 used");
    expect(grantText({ ceiling_usd: "10.0000", spent_this_month_usd: "10.0000" })).toBe("Ceiling $10.00 a month · $10.00 used (reached)");
    expect(grantText({ ceiling_usd: null, spent_this_month_usd: "4.0000" })).toBe("No ceiling · $4.00 spent this month");
  });
});
