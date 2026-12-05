// The automatic sign-out after 30 minutes without activity, with a warning 2 minutes before.

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { idleMinutes } from "../app/IdleSignOut";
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

afterEach(() => {
  vi.useRealTimers();
});

async function asKarim() {
  // Only the clock and the once-a-second check are faked; everything else runs normally.
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Prof\. Karim Nassar/ }));
  await screen.findByRole("heading", { name: "Your teams" });
}

const minutes = async (n: number) => {
  await act(async () => {
    vi.advanceTimersByTime(n * 60_000);
  });
};

describe("Automatic sign-out", () => {
  it("warns 2 minutes before, then signs out after 30 minutes without activity", async () => {
    await asKarim();
    await minutes(27);
    expect(screen.queryByRole("dialog", { name: "Are you still there?" })).toBeNull();
    await minutes(1.5);
    expect(screen.getByRole("dialog", { name: "Are you still there?" })).toBeInTheDocument();
    await minutes(2);
    vi.useRealTimers();
    expect(await screen.findByText("You were signed out after 30 minutes without activity.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Your teams" })).toBeNull();
  });

  it("activity, or Stay signed in, starts the 30 minutes again", async () => {
    await asKarim();
    await minutes(20);
    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
    });
    await minutes(20); // 40 minutes in, 20 since the key press
    expect(screen.getByRole("heading", { name: "Your teams" })).toBeInTheDocument();
    await minutes(9); // 29 since the key press: the warning
    const dialog = screen.getByRole("dialog", { name: "Are you still there?" });
    act(() => {
      (dialog.querySelector(".btn-primary") as HTMLButtonElement).click(); // Stay signed in
    });
    await minutes(5);
    expect(screen.getByRole("heading", { name: "Your teams" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Are you still there?" })).toBeNull();
  });

  it("reads the time limit from the settings: 30 by default, 0 turns it off", () => {
    expect(idleMinutes(undefined)).toBe(30);
    expect(idleMinutes("")).toBe(30);
    expect(idleMinutes("60")).toBe(60);
    expect(idleMinutes("0")).toBe(0);
    expect(idleMinutes("soon")).toBe(30);
  });
});
