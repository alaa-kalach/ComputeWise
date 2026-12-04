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

const SUMMARY = "Spending reached $52.50 last week, up 5.0% from $50.00. FYP Team 2 spent the most at $41.00.";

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

  it("asks the analyst one of the week's questions when it is clicked", async () => {
    world.weeklySummary = SUMMARY;
    world.weeklyQuestions = ["Why did FYP Team 2 spend more last week than the week before?"];
    const report = await openAs(/Karim Nassar/);
    const ask = await within(report).findByRole("group", { name: "Ask the analyst why" });
    await userEvent.click(within(ask).getByRole("button", { name: /Why did FYP Team 2 spend more/ }));
    const chat = await screen.findByRole("dialog", { name: "Ask the analyst" });
    // the mock analyst repeats the question it was asked
    expect(await within(chat).findByText(/You asked: "Why did FYP Team 2 spend more last week/)).toBeInTheDocument();
  });

  it("shows the questions even on a week with no summary", async () => {
    world.weeklySummary = null;
    world.weeklyQuestions = ["Which of my teams is closest to running out of budget, and why?"];
    const report = await openAs(/Karim Nassar/);
    expect(await within(report).findByRole("button", { name: /closest to running out/ })).toBeInTheDocument();
    expect(within(report).queryByText(/Written by AI/)).toBeNull();
  });

  it("asks a question from a weekly email's link once the person has signed in", async () => {
    window.history.pushState({}, "", "/?ask=" + encodeURIComponent("Which professors are close to their budget ceiling?"));
    render(<App />);
    expect(window.location.search).toBe(""); // taken out of the address, so a refresh doesn't ask again
    await userEvent.click(await screen.findByRole("button", { name: /Department admin$/ }));
    const chat = await screen.findByRole("dialog", { name: "Ask the analyst" });
    expect(await within(chat).findByText(/You asked: "Which professors are close to their budget ceiling\?"/)).toBeInTheDocument();
  });

  it("opens the chat empty to ask something else", async () => {
    world.weeklyQuestions = ["Which of my teams is closest to running out of budget, and why?"];
    const report = await openAs(/Karim Nassar/);
    await userEvent.click(await within(report).findByRole("button", { name: "Ask something else →" }));
    const chat = await screen.findByRole("dialog", { name: "Ask the analyst" });
    expect(within(chat).getByLabelText("Your question")).toHaveFocus();
    expect(within(chat).queryByText(/You asked/)).toBeNull(); // nothing asked for him
  });

  it("says how many proposals were made that week, next to the week's total", async () => {
    const report = await openAs(/Karim Nassar/);
    expect(await within(report).findByText("No proposals were made that week.")).toBeInTheDocument();
    expect(within(report).queryByText(/agent alerts/i)).toBeNull();
  });
});
