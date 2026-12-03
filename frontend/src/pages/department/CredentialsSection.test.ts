import { describe, expect, it } from "vitest";
import { balanceText } from "./CredentialsSection";

const now = new Date("2026-12-03T12:00:00Z");

describe("balanceText", () => {
  it("says so when the provider has not answered yet", () => {
    expect(balanceText({ balance_usd: null, balance_prepaid: null, balance_checked_at: null }, now)).toBe("Balance not read yet");
    expect(balanceText({}, now)).toBe("Balance not read yet");
  });
  it("shows the money and how old the reading is", () => {
    const c = { balance_usd: "9.9986", balance_prepaid: true, balance_checked_at: "2026-12-03T11:40:00Z" };
    expect(balanceText(c, now)).toBe("Balance $10.00, read 20 min ago");
  });
  it("switches to hours", () => {
    const c = { balance_usd: "5.0000", balance_prepaid: true, balance_checked_at: "2026-12-03T08:00:00Z" };
    expect(balanceText(c, now)).toBe("Balance $5.00, read 4 hours ago");
  });
  it("says a postpaid account cannot run dry", () => {
    const c = { balance_usd: "0.0000", balance_prepaid: false, balance_checked_at: "2026-12-03T11:59:00Z" };
    expect(balanceText(c, now)).toContain("Postpaid");
  });
});
