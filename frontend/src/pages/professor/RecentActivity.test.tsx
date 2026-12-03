import { describe, expect, it } from "vitest";

import { ago } from "./RecentActivity";

const now = new Date("2026-12-03T12:00:00Z");
const before = (minutes: number) => new Date(now.getTime() - minutes * 60_000).toISOString();

describe("ago", () => {
  it("says how long ago in plain words", () => {
    expect(ago(before(0), now)).toBe("just now");
    expect(ago(before(5), now)).toBe("5 min ago");
    expect(ago(before(180), now)).toBe("3 h ago");
    expect(ago(before(3 * 24 * 60), now)).toBe("3 days ago");
  });
});
