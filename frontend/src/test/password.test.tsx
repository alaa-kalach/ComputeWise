// The sign-in page's password field: an eye shows what was typed, and hides it again.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { PasswordInput } from "../components/ui";

function Form({ onSubmit }: { onSubmit: () => void }) {
  const [pw, setPw] = useState("");
  return (
    <form onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
      <label htmlFor="password">Password</label>
      <PasswordInput id="password" required value={pw} onChange={setPw} />
    </form>
  );
}

describe("PasswordInput", () => {
  it("is hidden at first, and the eye shows then hides what was typed", async () => {
    render(<Form onSubmit={() => undefined} />);
    const input = screen.getByLabelText("Password");
    await userEvent.type(input, "s3cret-typo");
    expect(input).toHaveAttribute("type", "password");

    await userEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(input).toHaveAttribute("type", "text");
    expect(input).toHaveValue("s3cret-typo");
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(input).toHaveAttribute("type", "password");
  });

  it("the eye never submits the form, and typing goes on while it is shown", async () => {
    const onSubmit = vi.fn();
    render(<Form onSubmit={onSubmit} />);
    const input = screen.getByLabelText("Password");
    await userEvent.type(input, "abc");
    await userEvent.click(screen.getByRole("button", { name: "Show password" }));
    await userEvent.type(input, "def");
    expect(input).toHaveValue("abcdef");
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
