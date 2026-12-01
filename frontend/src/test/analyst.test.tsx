// Ask the analyst (Person 2): the box on the professor and department dashboards, on the mocks.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";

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

async function signInAs(name: RegExp) {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name }));
}

async function ask(question: string) {
  const section = (await screen.findByRole("heading", { name: "Ask the analyst" })).closest("section") as HTMLElement;
  await userEvent.type(within(section).getByLabelText("Your question"), question);
  await userEvent.click(within(section).getByRole("button", { name: "Ask" }));
  return section;
}

describe("Ask the analyst", () => {
  it("answers a professor about his own teams only", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const section = await ask("How is FYP Team 1 doing?");
    const answer = await within(section).findByText(/Mock answer/);
    expect(answer.textContent).toContain("FYP Team 1, FYP Team 2");
    expect(answer.textContent).not.toContain("Research Lab");
    expect(within(section).getByText(/Looked at: list my teams/)).toBeInTheDocument();
  });

  it("answers the department about every team", async () => {
    await signInAs(/Department admin/);
    const section = await ask("Which team spends the most?");
    expect((await within(section).findByText(/Mock answer/)).textContent).toContain("Research Lab");
  });

  it("is not on a student's dashboard", async () => {
    await signInAs(/Omar Itani/);
    await screen.findByText(/You can spend/);
    expect(screen.queryByRole("heading", { name: "Ask the analyst" })).toBeNull();
  });

  it("does not send an empty question", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const section = (await screen.findByRole("heading", { name: "Ask the analyst" })).closest("section") as HTMLElement;
    expect(within(section).getByRole("button", { name: "Ask" })).toBeDisabled();
  });
});