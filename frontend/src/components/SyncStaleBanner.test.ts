import { describe, expect, it } from "vitest";
import { syncStaleText } from "./SyncStaleBanner";

const now = new Date("2026-12-02T12:00:00Z");

describe("syncStaleText", () => {
  it("says so when the sync has never run", () => {
    expect(syncStaleText(null, now)).toContain("has not run yet");
  });
  it("counts minutes for a recent run", () => {
    expect(syncStaleText("2026-12-02T11:30:00Z", now)).toContain("30 minutes ago");
  });
  it("switches to hours", () => {
    expect(syncStaleText("2026-12-02T08:00:00Z", now)).toContain("4 hours ago");
  });
  it("switches to days", () => {
    expect(syncStaleText("2026-11-29T12:00:00Z", now)).toContain("3 days ago");
  });
});
