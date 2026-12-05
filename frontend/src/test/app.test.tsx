// The C1 "done when" (sign in, land on a dashboard per role, switch views) and the C4 flows,
// on the mocks, through the real components.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { GROUPS, LAB, MEMBERS, world } from "../mocks/world";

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

describe("C1: shell", () => {
  it("lands each role on its own dashboard", async () => {
    await signInAs(/Prof\. Karim Nassar/);
    expect(await screen.findByRole("heading", { name: "Access requests" })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/professor");
  });

  it("offers a view switch to someone with two roles", async () => {
    await signInAs(/Admin who is also a professor/);
    expect(await screen.findByRole("heading", { name: "Department dashboard" })).toBeInTheDocument();
    const views = screen.getByRole("group", { name: "Switch view" });
    await userEvent.click(within(views).getByRole("button", { name: "Professor" }));
    expect(await screen.findByRole("heading", { name: "Access requests" })).toBeInTheDocument();
  });

  it("shows no view switch for a single role, and signs out", async () => {
    await signInAs(/Omar Itani/);
    await screen.findByText(/You can spend/);
    expect(screen.queryByRole("group", { name: "Switch view" })).toBeNull();
    expect(window.location.pathname).toBe("/me");
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText(/pick someone from the seed data/)).toBeInTheDocument();
    expect(window.location.pathname).toBe("/"); // not left on /me
  });

  it("opening a dashboard link while signed out shows the sign-in page at /", async () => {
    window.history.pushState({}, "", "/professor");
    render(<App />);
    expect(await screen.findByText(/pick someone from the seed data/)).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });
});

describe("Fixes from the Week 4 check", () => {
  it("shows a student's new key once on the professor dashboard, with revoked keys behind a toggle", async () => {
    world.keys = world.keys.map((k) => (k.id === "k1" ? { ...k, status: "disabled" as const } : k));
    await signInAs(/Prof\. Karim Nassar/);
    const section = (await screen.findByRole("heading", { name: "Keys and pods" })).closest("section") as HTMLElement;
    expect(within(section).queryByText("Revoked")).toBeNull();
    await userEvent.click(within(section).getByRole("button", { name: "Show revoked keys (1)" }));
    expect(within(section).getByText("Revoked")).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Hide revoked keys" }));
    expect(within(section).queryByText("Revoked")).toBeNull();
  });

  it("picks up someone else's change when the window gets focus again, without a reload", async () => {
    await signInAs(/Sara Mansour/);
    const fyp1 = (await screen.findByRole("heading", { name: "FYP Team 1" })).closest("section") as HTMLElement;
    expect(within(fyp1).queryByRole("button", { name: "Get a new key" })).toBeNull();
    // Karim revokes her key in another window
    world.keys = world.keys.map((k) => (k.id === "k1" ? { ...k, status: "disabled" as const } : k));
    window.dispatchEvent(new Event("focus"));
    expect(await within(fyp1).findByRole("button", { name: "Get a new key" })).toBeInTheDocument();
  });

  it("drops a team its professor deleted, and shows a rename, without a reload", async () => {
    await signInAs(/Sara Mansour/);
    expect(await screen.findByRole("heading", { name: "Research Lab" })).toBeInTheDocument();
    // In another window, Rania deletes the Research Lab and Karim renames FYP Team 1.
    GROUPS.find((g) => g.id === LAB)!.archived = true;
    MEMBERS[LAB] = [];
    GROUPS.find((g) => g.name === "FYP Team 1")!.name = "Capstone";
    window.dispatchEvent(new Event("focus"));
    expect(await screen.findByRole("heading", { name: "Capstone" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Research Lab" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).not.toHaveTextContent("Research Lab");
  });
});

describe("C4: user dashboard", () => {
  it("lets a student whose key was revoked get a new one", async () => {
    world.keys = world.keys.map((k) => (k.id === "k1" ? { ...k, status: "disabled" as const } : k));
    await signInAs(/Sara Mansour/);
    const fyp1 = (await screen.findByRole("heading", { name: "FYP Team 1" })).closest("section") as HTMLElement;
    expect(within(fyp1).getByText(/revoked your previous key/)).toBeInTheDocument();
    await userEvent.click(within(fyp1).getByRole("button", { name: "Get a new key" }));
    expect(await screen.findByRole("dialog", { name: "Your OpenRouter key" })).toBeInTheDocument();
    expect(screen.getByText(/^sk-or-v1-/)).toBeInTheDocument();
  });

  it("names each team's professor", async () => {
    await signInAs(/Sara Mansour/);
    const fyp1 = (await screen.findByRole("heading", { name: "FYP Team 1" })).closest("section") as HTMLElement;
    const lab = screen.getByRole("heading", { name: "Research Lab" }).closest("section") as HTMLElement;
    expect(within(fyp1).getByText(/^Prof\. Karim Nassar ·/)).toBeInTheDocument();
    expect(within(lab).getByText(/^Prof\. Rania Khoury ·/)).toBeInTheDocument();
    expect(screen.getByText("FYP Team 1 · Prof. Karim Nassar")).toBeInTheDocument(); // the summary at the top
  });

  it("shows each professor's budget separately", async () => {
    await signInAs(/Sara Mansour/);
    const hero = await screen.findByRole("heading", { level: 1 });
    expect(hero).toHaveTextContent("You can spend $11.50 in FYP Team 1 and $24.80 in Research Lab this month.");
    expect(screen.getByRole("heading", { name: "FYP Team 1" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Research Lab" })).toBeInTheDocument();
    expect(screen.getAllByRole("meter")).toHaveLength(2);
  });

  it("shows what the student himself has spent, out of his total", async () => {
    await signInAs(/Sara Mansour/);
    const line = await screen.findByText(/You've spent/);
    // Seed: $8.50 of $20 in FYP Team 1 and $15.20 of $40 in Research Lab.
    expect(line).toHaveTextContent("You've spent $23.70 / $60.00 this month.");
  });

  it("shows what the student has left in each group, out of his total there", async () => {
    await signInAs(/Sara Mansour/);
    await screen.findByText(/You've spent/);
    const values = [...document.querySelectorAll(".gauge-value")].map((v) => v.textContent);
    expect(values).toEqual(["$11.50 / $20.00 left", "$24.80 / $40.00 left"]);
  });

  it("tells the student the watchdog stopped his pod with less than 5 minutes of budget left", async () => {
    world.pods = world.pods.map((p) => (p.id === "res_lina_pod" ? { ...p, stopped_by: "watchdog" as const } : p));
    await signInAs(/Lina Saleh/);
    expect(await screen.findByText(/Stopped automatically: less than 5 minutes of budget was left\./)).toBeInTheDocument();
  });

  it("requests access and shows it as waiting", async () => {
    await signInAs(/Lina Saleh/);
    const ai = (await screen.findByRole("heading", { name: "AI models" })).closest(".panel") as HTMLElement;
    await userEvent.click(within(ai).getByRole("button", { name: "Request access" }));
    await userEvent.type(screen.getByLabelText("What do you need it for?"), "Captions for the demo");
    await userEvent.click(screen.getByRole("button", { name: "Send request" }));
    expect(await within(ai).findByText("Waiting for your professor")).toBeInTheDocument();
  });

  it("warns when the team budget runs low", async () => {
    await signInAs(/Lina Saleh/);
    expect(await screen.findByText(/has used 82% of its \$50/)).toBeInTheDocument();
    expect(screen.getByText("Running low")).toBeInTheDocument();
  });

  it("launches a pod from the form", async () => {
    await signInAs(/Omar Itani/);
    await userEvent.click(await screen.findByRole("button", { name: "Launch a pod" }));
    await userEvent.click(await screen.findByRole("radio", { name: /RTX A5000/ }));
    expect(screen.getByRole("radio", { name: /H100 PCIe/ })).toBeDisabled(); // none free
    await userEvent.click(screen.getByRole("button", { name: "Launch RTX A5000" }));
    expect(await screen.findByText(/RunPod is starting the machine/)).toBeInTheDocument();
    expect(screen.getAllByText("Starting").length).toBeGreaterThan(0);
  });

  it("updates the pod's tag when it is already up by the time you connect", async () => {
    await signInAs(/Omar Itani/);
    await userEvent.click(await screen.findByRole("button", { name: "Launch a pod" }));
    await userEvent.click(await screen.findByRole("radio", { name: /RTX A5000/ }));
    await userEvent.click(screen.getByRole("button", { name: "Launch RTX A5000" }));
    await userEvent.click(await screen.findByRole("button", { name: "Hide connection" }));
    // RunPod finished starting while the details were closed; the list still says "Starting".
    for (const p of world.pods) if (p.state === "starting") p.ready_at = 0;
    const card = screen.getByText(/RTX A5000/).closest(".item") as HTMLElement;
    expect(within(card).getByText("Starting")).toBeInTheDocument();
    await userEvent.click(within(card).getByRole("button", { name: "Connect" }));
    expect(await within(card).findByText("Running")).toBeInTheDocument();
  });

  it("connects through Jupyter only: no SSH commands, and no Jupyter switch at launch", async () => {
    await signInAs(/Omar Itani/);
    await userEvent.click(await screen.findByRole("button", { name: "Launch a pod" }));
    expect(screen.queryByLabelText("Start Jupyter")).toBeNull();
    await userEvent.click(await screen.findByRole("radio", { name: /RTX A5000/ }));
    await userEvent.click(screen.getByRole("button", { name: "Launch RTX A5000" }));
    await screen.findByText(/RunPod is starting the machine/);
    for (const p of world.pods) if (p.state === "starting") p.ready_at = 0;
    await userEvent.click(await screen.findByRole("button", { name: "Hide connection" }));
    const card = screen.getByText(/RTX A5000/).closest(".item") as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "Connect" }));
    expect(await within(card).findByRole("link", { name: "Open Jupyter in a new tab" })).toBeInTheDocument();
    expect(within(card).getByText("Jupyter password")).toBeInTheDocument();
    expect(within(card).queryByText(/SSH/)).toBeNull();
  });
});