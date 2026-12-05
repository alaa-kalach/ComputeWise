import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "../../App";
import { installMocks, resetWorld, setMockPersona } from "../../mocks";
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

describe("Recent activity: how far back", () => {
  it("shows the last 24 hours first, and more on demand", async () => {
    installMocks();
    resetWorld();
    setMockPersona(null);
    window.history.pushState({}, "", "/");
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: /Karim Nassar/ }));
    const fold = (await screen.findByText("Recent activity")).closest("details") as HTMLElement;
    const range = within(fold).getByRole("group", { name: "How far back" });
    expect(within(range).getByRole("button", { name: "24 hours" })).toHaveAttribute("aria-pressed", "true");

    // 24 hours: the stopped pod is in, the revoked keys (3 and 4 days ago) are not
    expect(await within(fold).findAllByText("Stopped Omar Itani's pod (RTX A4000): team budget: less than 5 minutes left")).toHaveLength(2);
    expect(within(fold).queryByText("Revoked Sara Mansour's OpenRouter key")).toBeNull();

    // 7 days: the revoked keys are in, the budget changes (12 and 13 days ago) are not
    await userEvent.click(within(range).getByRole("button", { name: "7 days" }));
    expect(await within(fold).findAllByText("Revoked Sara Mansour's OpenRouter key")).toHaveLength(2);
    expect(within(fold).queryByText("Set the team's budget to $50.00 a month")).toBeNull();

    await userEvent.click(within(range).getByRole("button", { name: "30 days" }));
    expect(await within(fold).findAllByText("Set the team's budget to $50.00 a month")).toHaveLength(2);

    // 90 days: as far back as the analyst reads
    expect(within(range).getByRole("button", { name: "90 days" })).toBeInTheDocument();
  });
});
