// The professor dashboard: the ribbon, the team cards' menu, and
// the keys-and-pods table with its filters and confirmations. On the mocks.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { PROF_A, world } from "../mocks/world";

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

async function asKarim() {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Prof\. Karim Nassar/ }));
  await screen.findByRole("heading", { name: "Your teams" });
}

const section = (name: string) =>
  screen.getByRole("heading", { name }).closest("section") as HTMLElement;

describe("Professor dashboard", () => {
  it("says when the sync last ran, even if his teams have nothing new to read", async () => {
    world.lastReading = new Date(Date.now() - 24 * 86_400_000).toISOString(); // nothing read for 24 days
    world.lastSync = new Date(Date.now() - 3 * 60_000).toISOString(); // but the sync ran 3 minutes ago
    await asKarim();
    expect(screen.getByText("Usage last synced 3 min ago.")).toBeInTheDocument();
  });

  it("shows a date, not thousands of minutes, when the sync is long gone", async () => {
    world.lastSync = new Date(Date.now() - 3 * 86_400_000).toISOString();
    await asKarim();
    expect(screen.getByText(/^Usage last synced [A-Z][a-z]{2} \d{1,2}, /)).toBeInTheDocument();
    expect(screen.queryByText(/^Usage last synced \d+ min ago/)).toBeNull();
  });

  it("lists the latest changes to his teams under Recent activity, folded until opened", async () => {
    await asKarim();
    const summary = screen.getByText("Recent activity");
    const fold = summary.closest("details") as HTMLDetailsElement;
    expect(fold.open).toBe(false); // folded like Last week's report, so it doesn't fill the page
    await userEvent.click(summary);
    expect(fold.open).toBe(true);
    const list = within(fold);
    expect((await list.findAllByText(/^Stopped .*pod/)).length).toBeGreaterThan(0);
    expect(list.getAllByText(/FYP Team 1/).length).toBeGreaterThan(0);
  });

  it("shows all of his money in the ribbon, with its numbers as the legend", async () => {
    await asKarim();
    expect(screen.getByRole("img", { name: /Your money this month\. FYP Team 1: \$20\.80 spent/ })).toBeInTheDocument();
    const legend = (label: string) => screen.getByText(label).closest("div")!.querySelector("dd")!.textContent;
    expect(legend("Spent by your teams")).toBe("$61.80");
    expect(legend("Left in your teams")).toBe("$88.20");
    expect(legend("Not given to a team yet")).toBe("$300.00");
    expect(legend("Your budget from the department")).toBe("$400.00");
  });

  it("puts what needs a decision first", async () => {
    await asKarim();
    const attention = section("Needs your attention");
    expect(within(attention).getByRole("heading", { name: "Access requests" })).toBeInTheDocument();
    expect(within(attention).getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("shows each team as a card, with the rarer actions in its menu", async () => {
    await asKarim();
    const card = screen.getByRole("heading", { name: "FYP Team 2" }).closest("article") as HTMLElement;
    expect(within(card).getByText("$9.00", { selector: ".team-left-amount" })).toBeInTheDocument();
    expect(within(card).getByText("Running low")).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Edit budget" })).toBeNull();
    await userEvent.click(within(card).getByRole("button", { name: "More for FYP Team 2" }));
    expect(within(card).getByRole("menuitem", { name: "Adjust balance" })).toBeInTheDocument();
    await userEvent.click(within(card).getByRole("menuitem", { name: "Edit budget" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("won't remove more than a team has left", async () => {
    await asKarim();
    const card = screen.getByRole("heading", { name: "FYP Team 2" }).closest("article") as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "More for FYP Team 2" }));
    await userEvent.click(within(card).getByRole("menuitem", { name: "Adjust balance" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("The team has $9.00 left this month.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Amount (USD)"), "50");
    await userEvent.type(within(dialog).getByLabelText("Reason"), "Typo");
    expect(within(dialog).getByRole("alert")).toHaveTextContent("You can remove at most $9.00.");
    expect(within(dialog).getByRole("button", { name: "Save adjustment" })).toBeDisabled();
    await userEvent.clear(within(dialog).getByLabelText("Amount (USD)"));
    await userEvent.type(within(dialog).getByLabelText("Amount (USD)"), "9");
    expect(within(dialog).getByRole("button", { name: "Save adjustment" })).toBeEnabled();
  });

  it("filters keys and pods", async () => {
    await asKarim();
    const table = section("Keys and pods");
    expect(within(table).getAllByRole("row")).toHaveLength(4); // header + 3
    await userEvent.click(within(table).getByRole("button", { name: "Keys" }));
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(within(table).getByRole("rowheader", { name: "Sara Mansour" })).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Pods" }));
    expect(within(table).queryByRole("rowheader", { name: "Sara Mansour" })).toBeNull();
  });

  it("says why the watchdog stopped a pod: less than 5 minutes of budget left", async () => {
    world.pods = world.pods.map((p) => (p.id === "res_lina_pod" ? { ...p, stopped_by: "watchdog" as const } : p));
    await asKarim();
    expect(within(section("Keys and pods")).getByText(/less than 5 min of budget left, disk/)).toBeInTheDocument();
  });

  it("asks before terminating a stopped pod", async () => {
    await asKarim();
    const table = section("Keys and pods");
    await userEvent.click(within(table).getByRole("button", { name: "More for Lina Saleh's pod" }));
    await userEvent.click(within(table).getByRole("menuitem", { name: "Terminate pod" }));
    expect(await screen.findByRole("dialog", { name: "Terminate Lina Saleh's pod?" })).toBeInTheDocument();
  });

  it("folds last week's report away until it is opened", async () => {
    await asKarim();
    const summary = screen.getByText("Last week's report");
    expect(summary.closest("details")).not.toHaveAttribute("open");
  });
});
describe("Members: what happened to the invite email", () => {
  async function addToFirstTeam(email: string, name = "") {
    await asKarim();
    await userEvent.click(screen.getAllByRole("button", { name: "Members" })[0]);
    await userEvent.type(await screen.findByLabelText("Email"), email);
    if (name) await userEvent.type(screen.getByLabelText("Name"), name);
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
  }

  it("a new person: says the invite was emailed", async () => {
    await addToFirstTeam("new.one@students.example.edu", "New One");
    expect(await screen.findByText(/New One was added, and an invite was emailed to new\.one@students\.example\.edu/))
      .toBeInTheDocument();
  });

  it("the message is gone when the window is closed and opened again", async () => {
    await addToFirstTeam("new.three@students.example.edu", "New Three");
    expect(await screen.findByText(/New Three was added/)).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    await userEvent.click(screen.getAllByRole("button", { name: "Members" })[0]);
    await screen.findByRole("dialog");
    expect(screen.queryByText(/New Three was added/)).toBeNull();
  });

  it("a new person whose invite failed: warns, so it isn't silent", async () => {
    world.invitesFail = true;
    await addToFirstTeam("new.two@students.example.edu", "New Two");
    const warning = await screen.findByText(/New Two was added, but the invite email to new\.two@students\.example\.edu couldn't be sent/);
    expect(warning.closest(".notice")).toHaveClass("notice-warning");
  });

  it("someone with an account already: no email needed, and says so", async () => {
    await addToFirstTeam("maya.aoun@students.example.edu");
    expect(await screen.findByText(/Maya Aoun already had an account, so no email was sent/)).toBeInTheDocument();
  });
});

describe("Members: a student's limit vs what the team has left", () => {
  async function openFyp1Members() {
    await asKarim();
    const card = screen.getByRole("heading", { name: "FYP Team 1" }).closest("article, section, div.team") as HTMLElement;
    await userEvent.click(within(card ?? document.body).getAllByRole("button", { name: "Members" })[0]);
    return screen.findByRole("dialog");
  }

  it("a limit the team can't cover: says so when saved, and shows what he can spend now", async () => {
    const dialog = await openFyp1Members();
    const omar = (await within(dialog).findByText("Omar Itani")).closest(".item") as HTMLElement;
    expect(within(omar).queryByText(/Can spend .* now/)).toBeNull(); // $25 limit: the team covers it

    await userEvent.click(within(omar).getByRole("button", { name: "Change limit" }));
    const input = within(omar).getByLabelText("Monthly limit (USD)");
    await userEvent.clear(input);
    await userEvent.type(input, "100");
    await userEvent.click(within(omar).getByRole("button", { name: "Save" }));

    const omarAfter = (await within(dialog).findByText("Omar Itani")).closest(".item") as HTMLElement;
    expect(await within(omarAfter).findByText(/Saved\. FYP Team 1 has only \$[\d.,]+ left this month, so Omar Itani can spend at most that/))
      .toBeInTheDocument();
    expect(within(omarAfter).getByText(/Can spend \$[\d.,]+ now: the team has only that left this month/)).toBeInTheDocument();
  });

  it("a limit within what the team has left: no extra note", async () => {
    const dialog = await openFyp1Members();
    const omar = (await within(dialog).findByText("Omar Itani")).closest(".item") as HTMLElement;
    await userEvent.click(within(omar).getByRole("button", { name: "Change limit" }));
    const input = within(omar).getByLabelText("Monthly limit (USD)");
    await userEvent.clear(input);
    await userEvent.type(input, "30");
    await userEvent.click(within(omar).getByRole("button", { name: "Save" }));
    await within(dialog).findByText(/own limit: .* left of \$30\.00/);
    expect(within(dialog).queryByText(/Saved\. FYP Team 1 has only/)).toBeNull();
  });
});

describe("Budget ribbon: last month's rollover", () => {
  it("says how much the teams carried over, so spent + left + not given = budget + rolled over", async () => {
    await asKarim();
    const note = await screen.findByText(/^\+ \$[\d.,]+ rolled over from [A-Z][a-z]+, already in your teams$/);
    const amount = (text: string) => Number(text.replace(/[^\d.]/g, ""));
    const figure = (label: string) =>
      amount(screen.getByText(label).closest("div")!.querySelector("dd")!.textContent!);

    const rolled = amount(note.textContent!.split(" rolled")[0]);
    const shown = figure("Spent by your teams") + figure("Left in your teams") + figure("Not given to a team yet");
    expect(shown).toBeCloseTo(figure("Your budget from the department") + rolled, 2);
  });

  it("breaks his budget down when it includes his own money from last month", async () => {
    world.professorRollover[PROF_A] = "300";
    await asKarim();
    const legend = (label: string) => screen.getByText(label).closest("div")!.querySelector("dd")!.textContent;
    expect(legend("Your budget from the department")).toBe("$700.00");
    expect(screen.getByText(/^\$400\.00 a month \+ \$300\.00 unused from [A-Z][a-z]+$/)).toBeInTheDocument();
  });

  it("says nothing extra when his budget is just this month's amount", async () => {
    await asKarim();
    expect(screen.queryByText(/a month \+/)).toBeNull();
  });
});