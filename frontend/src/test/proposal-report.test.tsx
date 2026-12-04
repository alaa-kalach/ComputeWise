// Task 12: the department sees how the review's proposals were received.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { FYP1, FYP2, world } from "../mocks/world";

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

const hoursAgo = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();

function decided(id: string, kind: string, status: string, group: string, made: number, took: number, note: string | null = null) {
  const base = world.escalations[0];
  world.escalations.push({ ...base, id, kind, status, group_id: group, recipient_type: "professor",
    created_at: hoursAgo(made), decided_at: hoursAgo(made - took), note } as typeof base);
}

async function openAsDana() {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Department admin$/ }));
  return (await screen.findByRole("heading", { name: "How proposals were received" })).closest("section") as HTMLElement;
}

describe("Task 12: how proposals were received", () => {
  it("shows the approval rate per kind and why proposals were rejected", async () => {
    decided("e1", "propose_pod_stop", "approved", FYP1, 30, 2);
    decided("e2", "propose_pod_stop", "approved", FYP2, 20, 4);
    decided("e3", "propose_key_disable", "rejected", FYP1, 10, 3, "That spike was a planned run");
    const section = await openAsDana();

    // the seed's one waiting department proposal + the three above
    expect(await within(section).findByText(/3 of 4 decided, 67% approved, 1 still waiting/)).toBeInTheDocument();
    const pods = within(section).getByRole("rowheader", { name: "Stop a pod" }).closest("tr") as HTMLElement;
    expect(within(pods).getByText("100%")).toBeInTheDocument();
    expect(within(pods).getByText("3 h")).toBeInTheDocument(); // median of 2 h and 4 h
    const keys = within(section).getByRole("rowheader", { name: "Disable a key" }).closest("tr") as HTMLElement;
    expect(within(keys).getByText("0%")).toBeInTheDocument();
    expect(within(section).getByText("That spike was a planned run")).toBeInTheDocument();
  });

  it("picks up a professor's decision from another tab, without a reload", async () => {
    const section = await openAsDana();
    expect(await within(section).findByText("The one proposal hasn't been decided yet.")).toBeInTheDocument();
    // Karim rejects a proposal in his own tab
    decided("e9", "propose_pod_stop", "rejected", FYP1, 5, 1, "Decided elsewhere");
    window.dispatchEvent(new Event("focus"));
    expect(await within(section).findByText("Decided elsewhere")).toBeInTheDocument();
    expect(within(section).getByText(/1 of 2 decided, 0% approved, 1 still waiting/)).toBeInTheDocument();
  });

  it("can look at the last 30 days only", async () => {
    decided("old", "propose_pod_stop", "rejected", FYP1, 24 * 60, 1, "Old one");
    const section = await openAsDana();
    expect(await within(section).findByText("Old one")).toBeInTheDocument(); // all time
    await userEvent.click(within(section).getByRole("button", { name: "30 days" }));
    expect(await within(section).findByText("The one proposal hasn't been decided yet.")).toBeInTheDocument();
    expect(within(section).queryByText("Old one")).toBeNull();
  });
});
