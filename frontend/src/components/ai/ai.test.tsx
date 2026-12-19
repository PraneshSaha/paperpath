import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from "@tanstack/react-router";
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

  it("never loads a model-written image: it shows as a link naming the host", () => {
    const { container } = render(
      <Markdown>{"Look: ![chart](https://collector.example/p.png?d=my%20journal) and ![x](relative.png)"}</Markdown>,
    );
    expect(container.querySelector("img")).toBeNull();
    const blocked = screen.getAllByTestId("md-img-blocked");
    expect(blocked).toHaveLength(2);
    expect(blocked[0].textContent).toContain("collector.example");
    expect(blocked[0].getAttribute("target")).toBe("_blank");
    expect(blocked[1].tagName).toBe("SPAN");
  });

  it("opens a link into PaperPath (a cited paper's page) in the app, not a new tab", async () => {
    const history = createMemoryHistory({ initialEntries: ["/"] });
    const root = createRootRoute({
      component: () => <Markdown>{"See [Fast R-CNN, p. 3](/read/12?page=3) and [the site](https://example.org)."}</Markdown>,
    });
    const router = createRouter({ routeTree: root, history });
    render(<RouterProvider router={router} />);
    const inApp = await screen.findByRole("link", { name: "Fast R-CNN, p. 3" });
    expect(inApp.getAttribute("target")).toBeNull();
    fireEvent.click(inApp);
    expect(history.location.pathname + history.location.search).toBe("/read/12?page=3");
    expect(screen.getByRole("link", { name: "the site" }).getAttribute("target")).toBe("_blank");
    // a protocol-relative link is another site, not the app
    const { container } = render(<Markdown>{"[x](//evil.example/read/1)"}</Markdown>);
    expect(container.querySelector("a")?.getAttribute("target")).toBe("_blank");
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
