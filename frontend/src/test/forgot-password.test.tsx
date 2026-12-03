// "Forgot password?" on the sign-in page: asks Supabase to email a reset link back to this
// site, and never says whether the email has an account. Real (non-mock) mode, fake Supabase.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fake = vi.hoisted(() => {
  const state = {
    resets: [] as { email: string; redirectTo?: string }[],
    resetError: null as null | { message: string; status?: number },
  };
  const auth = {
    getSession: async () => ({ data: { session: null } }),
    onAuthStateChange: () => ({ data: { subscription: { unsubscribe: () => undefined } } }),
    signOut: async () => ({ error: null }),
    resetPasswordForEmail: async (email: string, options?: { redirectTo?: string }) => {
      if (state.resetError) return { data: null, error: state.resetError };
      state.resets.push({ email, redirectTo: options?.redirectTo });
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

const { App } = await import("../App");

beforeEach(() => {
  fake.state.resets = [];
  fake.state.resetError = null;
  window.history.replaceState({}, "", "/");
  sessionStorage.clear();
});

async function openReset(typedEmail = "") {
  render(<App />);
  if (typedEmail) await userEvent.type(await screen.findByLabelText("Email"), typedEmail);
  await userEvent.click(await screen.findByRole("button", { name: "Forgot password?" }));
  expect(await screen.findByRole("heading", { name: "Reset password" })).toBeInTheDocument();
}

describe("Forgot password?", () => {
  it("sends a reset link back to this site, with the email already typed in", async () => {
    await openReset("omar.itani@students.example.edu");
    expect(screen.getByLabelText("Email")).toHaveValue("omar.itani@students.example.edu");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByText(/a link to reset the password is on its way/)).toBeInTheDocument();
    expect(fake.state.resets).toEqual([
      { email: "omar.itani@students.example.edu", redirectTo: window.location.origin },
    ]);
  });

  it("says the same thing for any email: it never reveals who has an account", async () => {
    await openReset();
    await userEvent.type(screen.getByLabelText("Email"), "nobody@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(/If an account exists for/)).toBeInTheDocument();
    expect(screen.getByText("nobody@example.com")).toBeInTheDocument();
  });

  it("explains Supabase's rate limit instead of failing silently", async () => {
    fake.state.resetError = { message: "email rate limit exceeded", status: 429 };
    await openReset("omar.itani@students.example.edu");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(/Too many emails were asked for just now/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send reset link" })).toBeInTheDocument(); // can try again
  });

  it("goes back to the sign-in form", async () => {
    await openReset();
    await userEvent.click(screen.getByRole("button", { name: "Back to sign in" }));
    expect(await screen.findByRole("heading", { name: "Welcome back" })).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
  });
});
