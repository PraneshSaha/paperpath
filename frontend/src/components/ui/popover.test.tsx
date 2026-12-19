import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Popover } from "./popover";

// jsdom: the window is 1024 × 768 and elements measure 0 high, so only the growth decides
const at = (top: number) => ({ left: 100, top, right: 300, bottom: top + 18 });

describe("Popover placement for growing content (the Explain answer)", () => {
  it("opens above a selection near the bottom, pinned just over it, and says how tall it may get", () => {
    render(
      <Popover anchor={at(700)} onClose={() => undefined} label="Explanation" grow={384}>
        answer
      </Popover>,
    );
    const el = screen.getByRole("dialog", { name: "Explanation" });
    expect(el.style.bottom).toBe(`${768 - 700 + 6}px`); // grows upward, away from the text
    expect(el.style.top).toBe("");
    expect(el.style.getPropertyValue("--pop-room")).toBe(`${700 - 14}px`);
  });

  it("opens below a selection with room under it", () => {
    render(
      <Popover anchor={at(100)} onClose={() => undefined} label="Explanation" grow={384}>
        answer
      </Popover>,
    );
    const el = screen.getByRole("dialog", { name: "Explanation" });
    expect(el.style.top).toBe("124px");
    expect(el.style.bottom).toBe("");
  });

  it("without grow, keeps the measured placement (menus, cards)", () => {
    render(
      <Popover anchor={at(700)} onClose={() => undefined} label="Menu">
        items
      </Popover>,
    );
    expect(screen.getByRole("dialog", { name: "Menu" }).style.top).toBe("724px");
  });
});
