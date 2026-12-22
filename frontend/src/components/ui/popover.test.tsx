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

  it("without grow, content too tall for below opens above, or as low as fits, always on screen", () => {
    const tall = (h: number) => Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get: () => h });
    try {
      tall(300); // the Note a question form near the end of the page: room above
      const a = render(
        <Popover anchor={at(700)} onClose={() => undefined} label="Form">
          form
        </Popover>,
      );
      expect(a.getByRole("dialog", { name: "Form" }).style.top).toBe(`${700 - 300 - 6}px`);
      a.unmount();
      tall(500); // fits neither below nor above a mid-page anchor: as low as still fits
      const b = render(
        <Popover anchor={at(400)} onClose={() => undefined} label="Form">
          form
        </Popover>,
      );
      expect(b.getByRole("dialog", { name: "Form" }).style.top).toBe(`${768 - 500 - 8}px`);
    } finally {
      delete (HTMLElement.prototype as { scrollHeight?: number }).scrollHeight;
    }
  });
});
