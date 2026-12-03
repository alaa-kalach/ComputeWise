// Several accounts open in tabs of one browser (the demo: Dana, Karim and Sara side by side).
// Each tab keeps its own login, but Supabase tells every tab when ANY tab signs out. A sign-out
// in one tab must only close that tab.
//
// Real (non-mock) mode, with a fake Supabase client: `listener` is what Supabase would call,
// in this tab, for an auth event from this tab or from another one.

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Me } from "../lib/api/types";

type Listener = (event: string, session: unknown) => void;

const fake = vi.hoisted(() => {
  const state = { session: null as unknown, listener: null as Listener | null };
  const auth = {
    getSession: async () => ({ data: { session: state.session } }),
    onAuthStateChange: (cb: Listener) => {
      state.listener = cb;
      return { data: { subscription: { unsubscribe: () => undefined } } };
    },
    signOut: async () => {
      state.session = null; // this tab's own login is removed...
      state.listener?.("SIGNED_OUT", null); // ...and every tab is told
      return { error: null };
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
    id: "u-dana", name: "Dana Haddad", email: "dana.haddad@cs.example.edu", role: "department_admin",
    roles: ["department_admin"], department_ids: [], professor_id: null, memberships: [],
  }),
}));

const { AuthProvider, useAuth } = await import("../lib/auth");

function Who() {
  const { me, loading, signOut } = useAuth();
  if (loading) return <p>loading</p>;
  return me ? <button onClick={() => void signOut()}>Sign out {me.name}</button> : <p>Sign-in page</p>;
}

async function openDanasTab() {
  fake.state.session = { access_token: "dana-token" }; // Dana's login, saved in this tab
  render(<AuthProvider><Who /></AuthProvider>);
  expect(await screen.findByRole("button", { name: "Sign out Dana Haddad" })).toBeInTheDocument();
}

async function settle() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10)); // the check runs in a setTimeout
  });
}

beforeEach(() => {
  fake.state.session = null;
  fake.state.listener = null;
});

describe("sign-out with several accounts in one browser", () => {
  it("another tab signing out leaves this tab signed in", async () => {
    await openDanasTab();
    act(() => fake.state.listener?.("SIGNED_OUT", null)); // Omar signed out in his tab
    await settle();
    expect(screen.getByRole("button", { name: "Sign out Dana Haddad" })).toBeInTheDocument();
    expect(screen.queryByText("Sign-in page")).not.toBeInTheDocument();
  });

  it("signing out in this tab goes to the sign-in page", async () => {
    await openDanasTab();
    await userEvent.click(screen.getByRole("button", { name: "Sign out Dana Haddad" }));
    await settle();
    expect(screen.getByText("Sign-in page")).toBeInTheDocument();
  });

  it("this tab's own login ending (expired) goes to the sign-in page", async () => {
    await openDanasTab();
    fake.state.session = null; // Supabase removed this tab's login, then says SIGNED_OUT
    act(() => fake.state.listener?.("SIGNED_OUT", null));
    await settle();
    expect(screen.getByText("Sign-in page")).toBeInTheDocument();
  });
});
