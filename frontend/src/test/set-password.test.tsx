// Opening an invite or password-reset email: the person must choose a password before
// anything else, so they can sign in again next time. Real (non-mock) mode, through the real
// App, with a fake Supabase client and stub dashboards.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Me } from "../lib/api/types";
import { readAuthLink } from "../lib/authLink";

const fake = vi.hoisted(() => {
  const state = {
    session: null as unknown,
    updateError: null as string | null,
    updated: [] as string[],
  };
  const auth = {
    getSession: async () => ({ data: { session: state.session } }),
    onAuthStateChange: () => ({ data: { subscription: { unsubscribe: () => undefined } } }),
    signOut: async () => {
      state.session = null;
      return { error: null };
    },
    updateUser: async ({ password }: { password: string }) => {
      if (state.updateError) return { data: {}, error: { message: state.updateError } };
      state.updated.push(password);
      return { data: {}, error: null };
    },
  };
  return { state, client: { auth } };
});

vi.mock("../lib/supabase", () => ({ supabase: () => fake.client }));
vi.mock("../lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/api/client")>()),
  USE_MOCKS: false,
}));
vi.mock("../lib/api/endpoints", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/api/endpoints")>()),
  getMe: async (): Promise<Me> => ({
    id: "u-omar", name: "Omar Itani", email: "omar.itani@students.example.edu", role: "user",
    roles: ["user"], department_ids: [], professor_id: null, memberships: [],
  }),
}));
vi.mock("../pages/user/UserDashboard", () => ({ UserDashboard: () => <h1>Omar's dashboard</h1> }));
vi.mock("../app/Layout", () => ({ Layout: ({ children }: { children: unknown }) => children }));

const { App } = await import("../App");

const INVITE = "#access_token=t&refresh_token=r&expires_in=3600&token_type=bearer&type=invite";
const RECOVERY = "#access_token=t&refresh_token=r&expires_in=3600&token_type=bearer&type=recovery";

function openFromEmail(hash: string, signedIn = true) {
  window.history.replaceState({}, "", "/" + hash);
  fake.state.session = signedIn ? { access_token: "t" } : null;
  render(<App />);
}

beforeEach(() => {
  fake.state.updateError = null;
  fake.state.updated = [];
  sessionStorage.clear();
});

describe("readAuthLink", () => {
  it("knows an invite, a reset, an expired link, and a plain visit", () => {
    expect(readAuthLink(INVITE)).toEqual({ kind: "invite", error: null });
    expect(readAuthLink(RECOVERY)).toEqual({ kind: "recovery", error: null });
    expect(readAuthLink("#type=invite")).toEqual({ kind: null, error: null }); // no session in it
    expect(readAuthLink("#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid").error)
      .toMatch(/expired or was already used/);
    expect(readAuthLink("")).toEqual({ kind: null, error: null });
  });
});

describe("arriving from an invite email", () => {
  it("asks for a password first, then shows the dashboard", async () => {
    openFromEmail(INVITE);
    expect(await screen.findByRole("heading", { name: "Welcome" })).toBeInTheDocument();
    expect(screen.getByText("Omar Itani")).toBeInTheDocument();
    expect(screen.queryByText("Omar's dashboard")).toBeNull();

    await userEvent.type(screen.getByLabelText("Password"), "correct-horse-1");
    await userEvent.type(screen.getByLabelText("Type it again"), "correct-horse-1");
    await userEvent.click(screen.getByRole("button", { name: "Save password" }));

    expect(await screen.findByText("Omar's dashboard")).toBeInTheDocument();
    expect(fake.state.updated).toEqual(["correct-horse-1"]);
  });

  it("refuses a short password, or two that don't match, without calling Supabase", async () => {
    openFromEmail(INVITE);
    const save = await screen.findByRole("button", { name: "Save password" });
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.type(screen.getByLabelText("Type it again"), "short");
    await userEvent.click(save);
    expect(await screen.findByText("Your password needs at least 8 characters, a digit and a symbol.")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "long-enough-1");
    await userEvent.clear(screen.getByLabelText("Type it again"));
    await userEvent.type(screen.getByLabelText("Type it again"), "long-enough-2");
    await userEvent.click(save);
    expect(await screen.findByText("The two passwords don't match.")).toBeInTheDocument();
    expect(fake.state.updated).toEqual([]);
  });

  it("needs a letter, a digit and a symbol", async () => {
    openFromEmail(INVITE);
    const save = await screen.findByRole("button", { name: "Save password" });
    const tryPassword = async (pw: string) => {
      await userEvent.clear(screen.getByLabelText("Password"));
      await userEvent.type(screen.getByLabelText("Password"), pw);
      await userEvent.clear(screen.getByLabelText("Type it again"));
      await userEvent.type(screen.getByLabelText("Type it again"), pw);
      await userEvent.click(save);
    };
    await tryPassword("longpassword");
    expect(await screen.findByText("Your password needs a digit and a symbol.")).toBeInTheDocument();
    await tryPassword("12345678!");
    expect(await screen.findByText("Your password needs a letter.")).toBeInTheDocument();
    await tryPassword("password12");
    expect(await screen.findByText("Your password needs a symbol.")).toBeInTheDocument();
    expect(fake.state.updated).toEqual([]);
    await tryPassword("password12!");
    expect(await screen.findByText("Omar's dashboard")).toBeInTheDocument();
    expect(fake.state.updated).toEqual(["password12!"]);
  });

  it("shows Supabase's refusal and stays on the page", async () => {
    fake.state.updateError = "Password is known to be weak and easy to guess, please choose a different one.";
    openFromEmail(INVITE);
    await userEvent.type(await screen.findByLabelText("Password"), "password-123");
    await userEvent.type(screen.getByLabelText("Type it again"), "password-123");
    await userEvent.click(screen.getByRole("button", { name: "Save password" }));
    expect(await screen.findByText(/known to be weak/)).toBeInTheDocument();
    expect(screen.queryByText("Omar's dashboard")).toBeNull();
  });
});

describe("other arrivals", () => {
  it("a password-reset email asks for a new password", async () => {
    openFromEmail(RECOVERY);
    expect(await screen.findByRole("heading", { name: "New password" })).toBeInTheDocument();
    expect(screen.getByLabelText("New password")).toBeInTheDocument();
  });

  it("a normal visit while signed in goes straight to the dashboard", async () => {
    openFromEmail("");
    expect(await screen.findByText("Omar's dashboard")).toBeInTheDocument();
  });

  it("an expired link shows the sign-in page with a message, and cleans the address", async () => {
    openFromEmail("#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid", false);
    expect(await screen.findByText(/This link has expired or was already used/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Welcome back" })).toBeInTheDocument();
    expect(window.location.hash).toBe("");
  });
});
