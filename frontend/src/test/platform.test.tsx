// Task 30: the platform admin enrolls a department and invites its admin. He sees departments and
// their admins, nothing about professors, teams or spend.

import { render, screen, waitFor, within } from "@testing-library/react";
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

async function openAsNadim() {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Platform admin \(enrolls departments\)$/ }));
  await screen.findByRole("heading", { name: "Enrolled departments" });
}

const section = () => screen.getByRole("heading", { name: "Enrolled departments" }).closest("section") as HTMLElement;

describe("Task 30: platform admin", () => {
  it("lands on the departments page and sees who runs each one", async () => {
    await openAsNadim();
    expect(window.location.pathname).toBe("/platform");
    const row = within(section()).getByRole("rowheader", { name: /Computer Science/ }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Dana Haddad")).toBeInTheDocument();
    // no spend, budgets or professors' names anywhere on his page
    expect(screen.queryByText(/billable/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Karim/)).not.toBeInTheDocument();
  });

  it("creates a department and invites its first admin", async () => {
    await openAsNadim();
    await userEvent.click(screen.getByRole("button", { name: "New department" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Department name"), "Electrical Engineering");
    await userEvent.type(within(dialog).getByLabelText("Admin's name"), "Dr. Hala Mansour");
    await userEvent.type(within(dialog).getByLabelText("Admin's university email"), "hala.mansour@ee.example.edu");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create department" }));

    expect(await screen.findByText(/Electrical Engineering was created\. An invite to sign in was sent/)).toBeInTheDocument();
    const row = within(section()).getByRole("rowheader", { name: /Electrical Engineering/ }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Dr. Hala Mansour")).toBeInTheDocument();
    expect(within(row).getByText("Invited")).toBeInTheDocument();
  });

  it("refuses a department name that already exists", async () => {
    await openAsNadim();
    await userEvent.click(screen.getByRole("button", { name: "New department" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Department name"), "computer science");
    await userEvent.type(within(dialog).getByLabelText("Admin's name"), "X");
    await userEvent.type(within(dialog).getByLabelText("Admin's university email"), "x@cs.example.edu");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create department" }));
    expect(await within(dialog).findByText(/already exists/)).toBeInTheDocument();
  });

  it("adds a second admin to a department", async () => {
    await openAsNadim();
    await userEvent.click(screen.getByRole("button", { name: "Add an admin to Computer Science" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Admin's name"), "Deputy Head");
    await userEvent.type(within(dialog).getByLabelText("Admin's university email"), "deputy@cs.example.edu");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add admin" }));
    expect(await screen.findByText(/Deputy Head is now an admin of Computer Science/)).toBeInTheDocument();
  });

  it("drops the Invited tag once the admin has signed in, without a reload", async () => {
    await openAsNadim();
    await userEvent.click(screen.getByRole("button", { name: "New department" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Department name"), "Electrical Engineering");
    await userEvent.type(within(dialog).getByLabelText("Admin's name"), "Dr. Hala Mansour");
    await userEvent.type(within(dialog).getByLabelText("Admin's university email"), "hala.mansour@ee.example.edu");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create department" }));
    const row = () => within(section()).getByRole("rowheader", { name: /Electrical Engineering/ }).closest("tr") as HTMLElement;
    expect(await within(row()).findByText("Invited")).toBeInTheDocument();

    // She opens the invite email in another tab, sets her password and signs in
    world.departments = world.departments.map((d) => ({ ...d, admins: d.admins.map((a) => ({ ...a, signed_in: true })) }));
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => expect(within(row()).queryByText("Invited")).toBeNull());
  });

  it("the department admin gets no platform view", async () => {
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: /Department admin$/ }));
    await screen.findByRole("heading", { name: "Professors" });
    expect(screen.queryByRole("button", { name: "Platform" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Enrolled departments" })).not.toBeInTheDocument();
  });
});