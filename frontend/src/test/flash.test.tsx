// Messages shown after an action go away by themselves, wait while you're on them, and close with ×.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Flash, flashMs } from "../components/ui";

function Host({ initial }: { initial: string }) {
  const [note, setNote] = useState<string | null>(initial);
  return (
    <>
      <Flash text={note} onClose={() => setNote(null)} />
      <button onClick={() => setNote("Another thing happened.")}>again</button>
    </>
  );
}

const TEXT = "FYP Team test was created.";

describe("Flash", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("goes away by itself after a few seconds", () => {
    render(<Host initial={TEXT} />);
    expect(screen.getByText(TEXT)).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(flashMs(TEXT) - 100));
    expect(screen.getByText(TEXT)).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(200));
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it("closes at once with its × button", () => {
    render(<Host initial={TEXT} />);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it("waits while the mouse is on it", () => {
    render(<Host initial={TEXT} />);
    fireEvent.mouseEnter(screen.getByRole("status"));
    act(() => vi.advanceTimersByTime(60_000));
    expect(screen.getByText(TEXT)).toBeInTheDocument();
    fireEvent.mouseLeave(screen.getByRole("status"));
    act(() => vi.advanceTimersByTime(flashMs(TEXT) + 1));
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it("a new message starts its own clock", () => {
    render(<Host initial={TEXT} />);
    act(() => vi.advanceTimersByTime(flashMs(TEXT) - 500));
    fireEvent.click(screen.getByRole("button", { name: "again" }));
    act(() => vi.advanceTimersByTime(1_000));
    expect(screen.getByText("Another thing happened.")).toBeInTheDocument();
  });

  it("stays between 6 and 15 seconds", () => {
    expect(flashMs("Hi")).toBe(6_000);
    expect(flashMs("x".repeat(1000))).toBe(15_000);
  });
});
