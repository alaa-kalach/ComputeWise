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

async function openChat() {
  await userEvent.click(await screen.findByRole("button", { name: "Ask analyst" }));
  return screen.getByRole("dialog", { name: "Ask the analyst" });
}

async function send(chat: HTMLElement, question: string) {
  await userEvent.type(within(chat).getByLabelText("Your question"), question);
  await userEvent.click(within(chat).getByRole("button", { name: "Send" }));
}

describe("Ask the analyst (floating chat)", () => {
  it("opens from the corner button and answers a professor about his own teams only", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const chat = await openChat();
    await send(chat, "How is FYP Team 1 doing?");
    const answer = await within(chat).findByText(/Mock answer/);
    expect(answer.textContent).toContain("FYP Team 1, FYP Team 2");
    expect(answer.textContent).not.toContain("Research Lab");
    expect(within(chat).getByText(/Looked at: list my teams/)).toBeInTheDocument();
  });

  it("keeps the conversation for follow-up questions, and Clear empties it", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const chat = await openChat();
    await send(chat, "first question");
    await within(chat).findByText(/You asked: "first question"/);
    await send(chat, "and a follow-up");
    await within(chat).findByText(/You asked: "and a follow-up"/);
    expect(within(chat).getByText("first question")).toBeInTheDocument();
    await userEvent.click(within(chat).getByRole("button", { name: "Clear" }));
    expect(within(chat).queryByText("first question")).toBeNull();
  });

  it("sends with Enter and closes with the close button", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const chat = await openChat();
    await userEvent.type(within(chat).getByLabelText("Your question"), "quick one{Enter}");
    await within(chat).findByText(/You asked: "quick one"/);
    await userEvent.click(within(chat).getByRole("button", { name: "Close the chat" }));
    expect(screen.queryByRole("dialog", { name: "Ask the analyst" })).toBeNull();
  });

  it("starts empty with clickable examples", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    const chat = await openChat();
    await userEvent.click(within(chat).getByRole("button", { name: /Will any of my teams run out/ }));
    expect(await within(chat).findByText(/Mock answer/)).toBeInTheDocument();
  });

  it("answers the department about every team", async () => {
    await signInAs(/Department admin/);
    const chat = await openChat();
    await send(chat, "Which team spends the most?");
    expect((await within(chat).findByText(/Mock answer/)).textContent).toContain("Research Lab");
  });

  it("is not on a student's dashboard", async () => {
    await signInAs(/Omar Itani/);
    await screen.findByText(/You can spend/);
    expect(screen.queryByRole("button", { name: "Ask analyst" })).toBeNull();
  });
});