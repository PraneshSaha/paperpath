import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Composer } from "./composer";
import Markdown from "./markdown-impl";
import { RefChip } from "./refchip";

describe("Markdown", () => {
  it("renders math and lists but never raw HTML, and links can't reach the page", () => {
    const { container } = render(
      <Markdown>{"Hi <img src=x onerror=alert(1)> **bold** $x^2$\n\n- a\n- b\n\n[site](https://example.org)"}</Markdown>,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong")?.textContent).toBe("bold");
    expect(container.querySelector(".katex")).not.toBeNull();
    expect(container.querySelectorAll("li")).toHaveLength(2);
    const a = container.querySelector("a")!;
    expect(a.getAttribute("target")).toBe("_blank");
    expect(a.getAttribute("rel")).toContain("noopener");
  });
});

describe("RefChip", () => {
  it("is a button when it does something, an inert chip with a reason otherwise", async () => {
    const go = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <RefChip kind="section" onClick={go}>
          § 3 Method
        </RefChip>
        <RefChip kind="concept" title="Concept cards are coming in M3">
          RoI pooling
        </RefChip>
      </>,
    );
    await user.click(screen.getByRole("button", { name: /3 Method/ }));
    expect(go).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: /RoI pooling/ })).toBeNull();
    expect(screen.getByText("RoI pooling").closest("[title]")?.getAttribute("title")).toMatch(/M3/);
  });
});

describe("Composer", () => {
  it("sends on Enter, keeps Shift+Enter as a newline, and offers Stop while running", async () => {
    const send = vi.fn();
    const stop = vi.fn();
    const user = userEvent.setup();
    const { rerender } = render(<Composer onSend={send} onStop={stop} />);
    const box = screen.getByRole("textbox", { name: "Question" });
    await user.type(box, "line one{Shift>}{Enter}{/Shift}line two{Enter}");
    expect(send).toHaveBeenCalledWith("line one\nline two");
    expect((box as HTMLTextAreaElement).value).toBe("");
    rerender(<Composer onSend={send} onStop={stop} running />);
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(stop).toHaveBeenCalledOnce();
    rerender(<Composer onSend={send} disabled disabledReason="Set up an AI provider" />);
    expect(screen.getByRole("textbox", { name: "Question" })).toBeDisabled();
  });

  it("never sends from a disabled or running composer, nor a blank message", async () => {
    const send = vi.fn();
    const user = userEvent.setup();
    const { rerender } = render(<Composer onSend={send} onStop={() => {}} />);
    const box = screen.getByRole("textbox", { name: "Question" }) as HTMLTextAreaElement;
    // blank / whitespace-only: Enter does nothing and Send stays disabled
    await user.type(box, "   {Enter}");
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await user.clear(box);
    await user.type(box, "draft");
    // the provider goes away with a draft in the box: Enter must not send it
    rerender(<Composer onSend={send} disabled disabledReason="Set up an AI provider" />);
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Question" }), { key: "Enter" });
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    // and while an answer is running, Enter doesn't queue a second question
    rerender(<Composer onSend={send} onStop={() => {}} running />);
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Question" }), { key: "Enter" });
    expect(send).not.toHaveBeenCalled();
    // the draft survives both
    expect((screen.getByRole("textbox", { name: "Question" }) as HTMLTextAreaElement).value).toBe("draft");
  });
});
