// Task 10: turning the weekly email off and on, from the dashboard and from the email's link.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { MOCK_UNSUBSCRIBE_SIGNATURE, installMocks, resetWorld, setMockPersona } from "../mocks";
import { USER_IDS, world } from "../mocks/world";

beforeEach(() => {
  installMocks();
  resetWorld();
  setMockPersona(null);
  try {
    localStorage.clear();
    sessionStorage.clear();
  } catch {
    /* ignore */
  }
  window.history.pushState({}, "", "/");
});

async function reportAs(who: RegExp) {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: who }));
  return (await screen.findByRole("heading", { name: "Last week" })).closest("section") as HTMLElement;
}

describe("Task 10: the weekly email switch on the dashboard", () => {
  it("lets the professor turn his weekly email off and back on", async () => {
    const report = await reportAs(/Karim Nassar/);
    const box = await within(report).findByRole("checkbox", { name: "Email me this report every Monday" });
    expect(box).toBeChecked();
    await userEvent.click(box);
    expect(await within(report).findByRole("checkbox", { name: "Email me this report every Monday" })).not.toBeChecked();
    expect(world.emailOptOuts.has("karim:weekly_professor")).toBe(true);
    await userEvent.click(within(report).getByRole("checkbox", { name: "Email me this report every Monday" }));
    expect(await within(report).findByRole("checkbox", { name: "Email me this report every Monday" })).toBeChecked();
    expect(world.emailOptOuts.has("karim:weekly_professor")).toBe(false);
  });

  it("lets the department admin turn off the department's email for herself only", async () => {
    const report = await reportAs(/Department admin$/);
    await userEvent.click(await within(report).findByRole("checkbox", { name: "Email me this report every Monday" }));
    expect(await within(report).findByRole("checkbox", { name: "Email me this report every Monday" })).not.toBeChecked();
    expect([...world.emailOptOuts]).toEqual(["dana:weekly_department"]);
  });
});

describe("Task 10: the unsubscribe link", () => {
  const open = (u: string, k: string, s: string) => {
    window.history.pushState({}, "", `/unsubscribe?u=${u}&k=${k}&s=${s}`);
    render(<App />);
  };

  it("stops the email only when the button is pressed, without signing in", async () => {
    open(USER_IDS.karim, "weekly_professor", MOCK_UNSUBSCRIBE_SIGNATURE);
    const button = await screen.findByRole("button", { name: "Stop this email" });
    expect(world.emailOptOuts.size).toBe(0); // opening the link changes nothing
    await userEvent.click(button);
    expect(await screen.findByText(/Done: Prof. Karim Nassar won't get the weekly report on your teams anymore/)).toBeInTheDocument();
    expect(world.emailOptOuts.has("karim:weekly_professor")).toBe(true);
  });

  it("says so when the link was changed", async () => {
    open(USER_IDS.karim, "weekly_professor", "edited");
    await userEvent.click(await screen.findByRole("button", { name: "Stop this email" }));
    expect(await screen.findByText(/not valid/)).toBeInTheDocument();
    expect(world.emailOptOuts.size).toBe(0);
  });

  it("says so when the link is cut short", async () => {
    window.history.pushState({}, "", `/unsubscribe?u=${USER_IDS.karim}`);
    render(<App />);
    expect(await screen.findByText("This unsubscribe link is not complete.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop this email" })).toBeNull();
  });
});
