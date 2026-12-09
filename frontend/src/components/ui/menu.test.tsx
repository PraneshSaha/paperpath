import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Menu, MenuItem } from "./menu";

describe("Menu", () => {
  it("opens, moves with arrow keys, skips milestone items, closes on Esc and returns focus", async () => {
    const pick = vi.fn();
    const user = userEvent.setup();
    render(
      <Menu label="Add" trigger="Add">
        {(close) => (
          <>
            <MenuItem onSelect={() => (pick("a"), close())}>Alpha</MenuItem>
            <MenuItem soon="M2">Later</MenuItem>
            <MenuItem onSelect={() => (pick("b"), close())}>Beta</MenuItem>
          </>
        )}
      </Menu>,
    );
    const trigger = screen.getByRole("button", { name: "Add" });
    await user.click(trigger);
    expect(screen.getByRole("menuitem", { name: /Later/ })).toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Later/ })).toHaveAttribute("title", "Coming in M2");
    expect(screen.getByRole("menuitem", { name: "Alpha" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Beta" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Alpha" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
    await user.click(trigger);
    await user.click(screen.getByRole("menuitem", { name: "Beta" }));
    expect(pick).toHaveBeenCalledWith("b");
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
