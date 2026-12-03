// The "⋯" menu is placed with position: fixed next to its button, so a scrolling or clipping
// box (the keys-and-pods table) can't cut it off; near the bottom of the window it opens upwards.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RowMenu } from "../pages/professor/RowMenu";

function rect(top: number, height = 30, right = 900): DOMRect {
  return { top, bottom: top + height, left: right - 40, right, width: 40, height, x: right - 40, y: top, toJSON: () => ({}) } as DOMRect;
}

afterEach(() => vi.restoreAllMocks());

describe("RowMenu", () => {
  it("opens below its button, pinned to the window rather than to the table", async () => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(rect(200));
    render(<RowMenu label="More for Omar" items={[{ label: "Revoke key", onSelect: () => undefined, danger: true }]} />);
    await userEvent.click(screen.getByRole("button", { name: "More for Omar" }));
    const menu = screen.getByRole("menu");
    expect(menu.style.top).toBe("234px"); // 200 + 30 + 4
    expect(menu.style.right).toBe(`${window.innerWidth - 900}px`);
    expect(screen.getByRole("menuitem", { name: "Revoke key" })).toBeVisible();
  });

  it("opens upwards when the button is at the bottom of the window", async () => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(rect(window.innerHeight - 34));
    render(<RowMenu label="More for Lina" items={[{ label: "Terminate pod", onSelect: () => undefined, danger: true }]} />);
    await userEvent.click(screen.getByRole("button", { name: "More for Lina" }));
    const menu = screen.getByRole("menu");
    expect(menu.style.top).toBe("");
    expect(menu.style.bottom).toBe("38px"); // window bottom - button top + 4
  });
});
