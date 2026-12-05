// Ask the analyst: the box on the professor and department dashboards, on the mocks.

import { render, screen, within } from "@testing-library/react";
import { Formatted } from "../pages/reports/AskAnalyst";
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
    await userEvent.click(within(chat).getByRole("button", { name: /Which of my teams is running low/ }));
    expect(await within(chat).findByText(/Mock answer/)).toBeInTheDocument();
  });

  it("shows the department its own examples, about professors and accounts", async () => {
    await signInAs(/Department admin/);
    const chat = await openChat();
    expect(within(chat).getByRole("button", { name: /How much has each professor spent/ })).toBeInTheDocument();
    expect(within(chat).queryByRole("button", { name: /top-ups/ })).toBeNull();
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
describe("Formatted answers", () => {
  it("shows **bold** as bold and - lines as a list, with no stars left", () => {
    const { container } = render(<Formatted text={"Spend this month:\n\n- **FYP Team 1**: $0.00\n- **FYP Team 2**: $0.00\n\nNo spend yet."} />);
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(within(container).getByText("FYP Team 1").tagName).toBe("STRONG");
    expect(container.textContent).not.toContain("**");
  });

  it("numbers steps, and never turns the model's text into HTML", () => {
    const { container } = render(<Formatted text={"1. Open Keys and pods\n2. Click Stop\n<img src=x onerror=alert(1)>"} />);
    expect(container.querySelectorAll("ol li")).toHaveLength(2);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("keeps counting when a - list sits between numbered items (1, 2, 3, not 1, 1, 1)", () => {
    const { container } = render(<Formatted text={
      "1. **FYP Team 1**:\n- Sara stopped a pod.\n2. **FYP Team 2**:\n- No pods were stopped.\n3. **FYP Team 3**:\n- No pods were stopped."} />);
    expect([...container.querySelectorAll("ol")].map((ol) => ol.getAttribute("start"))).toEqual(["1", "2", "3"]);
    expect(container.querySelectorAll("ul li")).toHaveLength(3);
  });
});