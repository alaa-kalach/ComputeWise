// A professor creates and renames his teams from the dashboard. On the mocks.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { GROUPS, PROF_A, world } from "../mocks/world";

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

const teams = () => screen.getByRole("heading", { name: "Your teams" }).closest("section") as HTMLElement;

describe("Professor teams", () => {
  it("creates a new team, which appears as a card with no budget yet", async () => {
    await asKarim();
    await userEvent.click(within(teams()).getByRole("button", { name: "New team" }));
    const dialog = await screen.findByRole("dialog", { name: "New team" });
    await userEvent.type(within(dialog).getByLabelText("Team name"), "FYP Team 3");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create team" }));

    expect(await within(teams()).findByRole("heading", { name: "FYP Team 3" })).toBeInTheDocument();
    expect(within(teams()).getByText(/FYP Team 3 was created/)).toBeInTheDocument();
    expect(within(teams()).getByText("3 teams this month")).toBeInTheDocument();
    const card = within(teams()).getByRole("heading", { name: "FYP Team 3" }).closest("article") as HTMLElement;
    expect(within(card).getByText("No monthly budget set yet")).toBeInTheDocument();
    // Not "used up": it was never given money, so it asks for a budget instead.
    expect(within(card).getByText("No budget yet")).toBeInTheDocument();
    expect(within(card).queryByText("Used up")).toBeNull();
    expect(within(card).queryByText(/Budget used up/)).toBeNull();
    await userEvent.click(within(card).getByRole("button", { name: "Set budget" }));
    expect(await screen.findByRole("dialog", { name: /FYP Team 3/ })).toBeInTheDocument();
    expect(GROUPS.filter((g) => g.professor_id === PROF_A)).toHaveLength(3);
  });

  it("refuses a name he already uses, ignoring case", async () => {
    await asKarim();
    await userEvent.click(within(teams()).getByRole("button", { name: "New team" }));
    const dialog = await screen.findByRole("dialog", { name: "New team" });
    await userEvent.type(within(dialog).getByLabelText("Team name"), "fyp team 1");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create team" }));
    expect(await within(dialog).findByText("You already have a group with that name")).toBeInTheDocument();
    expect(GROUPS.filter((g) => g.professor_id === PROF_A)).toHaveLength(2);
  });

  it("renames a team from its menu", async () => {
    await asKarim();
    await userEvent.click(within(teams()).getByRole("button", { name: "More for FYP Team 2" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename FYP Team 2" });
    const input = within(dialog).getByLabelText("Team name");
    await userEvent.clear(input);
    await userEvent.type(input, "Capstone");
    await userEvent.click(within(dialog).getByRole("button", { name: "Rename" }));
    expect(await within(teams()).findByRole("heading", { name: "Capstone" })).toBeInTheDocument();
    expect(within(teams()).queryByRole("heading", { name: "FYP Team 2" })).toBeNull();
  });

  it("deletes a team: it disappears and its unspent money goes back to him", async () => {
    await asKarim();
    // FYP Team 2 has no live keys in the seed; take them away to be sure.
    for (const k of world.keys) if (k.group_id === GROUPS[1].id) k.status = "disabled";
    for (const x of world.pods) if (x.group_id === GROUPS[1].id) x.state = "terminated";
    await userEvent.click(within(teams()).getByRole("button", { name: "More for FYP Team 2" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Delete team" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete FYP Team 2?" });
    expect(within(dialog).getByText(/goes back to you/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete team" }));

    expect(await within(teams()).findByText(/FYP Team 2 was deleted\. Its unspent \$[\d.,]+ is yours to give again\./)).toBeInTheDocument();
    expect(within(teams()).queryByRole("heading", { name: "FYP Team 2" })).toBeNull();
    expect(within(teams()).getByText("1 team this month")).toBeInTheDocument();
    expect(GROUPS[1].archived).toBe(true);
  });

  it("refuses to delete a team whose keys or pods can still spend", async () => {
    await asKarim();
    await userEvent.click(within(teams()).getByRole("button", { name: "More for FYP Team 1" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Delete team" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete FYP Team 1?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete team" }));
    expect(await within(dialog).findByText(/Disable its keys and terminate its pods first/)).toBeInTheDocument();
    expect(GROUPS[0].archived).toBeUndefined();
  });

  it("Recent activity updates after a rename, without a page refresh", async () => {
    await asKarim();
    const summary = screen.getByText("Recent activity");
    await userEvent.click(summary);
    const fold = within(summary.closest("details") as HTMLElement);
    expect((await fold.findAllByText(/FYP Team 2/)).length).toBeGreaterThan(0);

    await userEvent.click(within(teams()).getByRole("button", { name: "More for FYP Team 2" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename FYP Team 2" });
    const input = within(dialog).getByLabelText("Team name");
    await userEvent.clear(input);
    await userEvent.type(input, "Capstone");
    await userEvent.click(within(dialog).getByRole("button", { name: "Rename" }));

    expect((await fold.findAllByText(/Capstone/)).length).toBeGreaterThan(0);
    expect(fold.queryByText(/FYP Team 2/)).toBeNull();
  });
});
