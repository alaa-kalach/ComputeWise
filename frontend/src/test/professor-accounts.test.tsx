// "Your accounts" on the professor dashboard: which provider account his teams use for each
// platform, adding his own, switching, and revoking. On the mocks.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { installMocks, resetWorld, setMockPersona } from "../mocks";
import { PROF_A, PROF_B, world } from "../mocks/world";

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

async function as(name: RegExp) {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name }));
  await screen.findByRole("heading", { name: "Your accounts" });
}

const accounts = () => screen.getByRole("heading", { name: "Your accounts" }).closest("section") as HTMLElement;
const panel = (provider: string) =>
  within(accounts()).getByRole("heading", { name: new RegExp(provider) }).closest(".panel") as HTMLElement;

describe("Your accounts", () => {
  it("shows which account each platform uses, and who pays for it", async () => {
    await as(/Prof\. Karim Nassar/);
    const or = within(await waitPanel("OpenRouter"));
    expect(or.getByText("CS Department OpenRouter")).toBeInTheDocument();
    expect(or.getByText("Department account: billed to you, up to $150.00")).toBeInTheDocument();
    const rp = within(panel("RunPod"));
    expect(rp.getByText("CS Department RunPod")).toBeInTheDocument();
  });

  it("lets a professor add his own account and switch his teams to it", async () => {
    await as(/Prof\. Karim Nassar/);
    await waitPanel("OpenRouter");
    await userEvent.click(within(accounts()).getByRole("button", { name: "Add your own account" }));
    const dialog = await screen.findByRole("dialog", { name: "Add your own account" });
    await userEvent.type(within(dialog).getByLabelText("Name"), "Nassar lab OpenRouter");
    await userEvent.type(within(dialog).getByLabelText("OpenRouter management key"), "sk-or-v1-test");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add account" }));

    // He already had a department account for OpenRouter, so it stays in use until he switches.
    await userEvent.click(await within(accounts()).findByRole("button", { name: "Use Nassar lab OpenRouter" }));
    const confirm = await screen.findByRole("dialog", { name: "Use Nassar lab OpenRouter?" });
    expect(within(confirm).getByText(/you pay the provider directly/)).toBeInTheDocument();
    await userEvent.click(within(confirm).getByRole("button", { name: "Switch account" }));

    expect(await within(accounts()).findByText("Your teams' new keys now come from Nassar lab OpenRouter.")).toBeInTheDocument();
    const own = world.credentials.find((c) => c.label === "Nassar lab OpenRouter")!;
    expect(world.bindings[PROF_A].openrouter).toBe(own.id);
    expect(world.bindings[PROF_A].runpod).toBe("cred-dept-rp"); // the other platform is untouched
    // The department account is still offered, to switch back.
    expect(within(panel("OpenRouter")).getByRole("button", { name: "Use CS Department OpenRouter" })).toBeInTheDocument();
  });

  it("refuses a key the provider would reject", async () => {
    await as(/Prof\. Karim Nassar/);
    await waitPanel("OpenRouter");
    await userEvent.click(within(accounts()).getByRole("button", { name: "Add your own account" }));
    const dialog = await screen.findByRole("dialog", { name: "Add your own account" });
    await userEvent.type(within(dialog).getByLabelText("Name"), "Wrong key");
    await userEvent.type(within(dialog).getByLabelText("OpenRouter management key"), "not-a-key");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add account" }));
    expect(await within(dialog).findByText(/openrouter rejected this key/)).toBeInTheDocument();
    expect(world.credentials.some((c) => c.label === "Wrong key")).toBe(false);
  });

  it("revoking his own account leaves that platform without one until he picks another", async () => {
    await as(/Prof\. Rania Khoury/);
    const or = within(await waitPanel("OpenRouter"));
    expect(or.getByText("Your own account: you pay the provider directly")).toBeInTheDocument();
    await userEvent.click(or.getByRole("button", { name: "Revoke Khoury lab OpenRouter" }));
    const confirm = await screen.findByRole("dialog", { name: "Revoke Khoury lab OpenRouter?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Revoke account" }));

    expect(await within(accounts()).findByText("Khoury lab OpenRouter was revoked.")).toBeInTheDocument();
    expect(within(panel("OpenRouter")).getByText(/ask the department to grant you one/)).toBeInTheDocument();
    expect(world.bindings[PROF_B].openrouter).toBeUndefined();
  });
});

async function waitPanel(provider: string): Promise<HTMLElement> {
  await within(accounts()).findByRole("heading", { name: new RegExp(provider) });
  return panel(provider);
}
