// Task 7: the LLM's summary at the top of the weekly report. Shown when the API has one;
// when it has none or fails, the report is shown exactly as before.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { world } from "../mocks/world";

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

const SUMMARY = "Spending reached $52.50 last week, up 5.0% from $50.00. 2 proposals are waiting for a decision.";

async function openAs(who: RegExp) {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: who }));
  return (await screen.findByRole("heading", { name: "Last week" })).closest("section") as HTMLElement;
}

describe("Task 7: weekly summary", () => {
  it("shows the summary above the department's report, marked as written by AI", async () => {
    world.weeklySummary = SUMMARY;
    const report = await openAs(/Department admin$/);
    const summary = await within(report).findByLabelText("Summary of last week");
    expect(within(summary).getByText(SUMMARY)).toBeInTheDocument();
    expect(within(summary).getByText(/Written by AI/)).toBeInTheDocument();
  });

  it("shows the professor his summary inside last week's report", async () => {
    world.weeklySummary = SUMMARY;
    const report = await openAs(/Karim Nassar/);
    expect(await within(report).findByText(SUMMARY)).toBeInTheDocument();
  });

  it("shows the report without a summary when there is none", async () => {
    world.weeklySummary = null;
    const report = await openAs(/Department admin$/);
    expect(within(report).getByText(/No spend recorded for this week/)).toBeInTheDocument();
    expect(within(report).queryByLabelText("Summary of last week")).toBeNull();
    expect(within(report).queryByText(/Written by AI/)).toBeNull();
  });
});
