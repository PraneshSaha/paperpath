import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Markdown from "../components/ai/markdown-impl";
import { holdBack, knownRef, parseRef, refLabel, type ReviewItem, stripMarkers } from "./answerRefs";

const items: ReviewItem[] = [
  { n: 1, key: "p1.problem", question: "What problem are the authors solving?", answer: "Slow region detectors.", removed: null },
  { n: 2, key: "p1.hypothesis", question: "What is their central hypothesis?", answer: "", removed: null },
  { n: 3, key: "p2.dim-x", question: "Speed: how fast?", answer: "Fast.", removed: "path" },
];

describe("answer markers", () => {
  it("parses answers and the pass, any case and spacing", () => {
    expect(parseRef(" a1 , A 3 ")).toEqual({ kind: "answers", ns: [1, 3] });
    expect(parseRef("PASS")).toEqual({ kind: "pass" });
  });

  it("keeps only numbers the thread knows, and drops a marker with none", () => {
    expect(knownRef({ kind: "answers", ns: [2, 9, 2] }, items)).toEqual({ kind: "answers", ns: [2] });
    expect(knownRef({ kind: "answers", ns: [9] }, items)).toBeNull();
  });

  it("holds back a partial marker at the end while it streams, and nothing else", () => {
    for (const tail of ["[", "[[", "[[A", "[[A1", "[[a1,", "[[A1, A", "[[pa", "[[A2]"]) expect(holdBack(`Good point. ${tail}`)).toBe("Good point. ");
    expect(holdBack("Done [[A1]] here")).toBe("Done [[A1]] here");
    expect(holdBack("A list [x] item")).toBe("A list [x] item");
    expect(holdBack("[[A1]] fine.")).toBe("[[A1]] fine.");
  });

  it("strips markers for the loading fallback and threads with no numbering", () => {
    const s = stripMarkers("[[A1]] This holds.\n\n[[pass]] Overall fine. [[A2]](x) ok");
    expect(s).not.toMatch(/\[\[/);
    expect(s).toContain("This holds.");
  });

  it("labels say which question, and a deleted path says so", () => {
    expect(refLabel({ kind: "answers", ns: [1] }, items)).toContain("What problem are the authors solving?");
    expect(refLabel({ kind: "answers", ns: [3] }, items)).toContain("(path deleted)");
    expect(refLabel({ kind: "pass" }, items)).toBe("On the whole pass");
  });
});

describe("Markdown with answer chips", () => {
  const md = [
    "[[A1]] This holds up.",
    "",
    "[[A1]] And another thing about it.",
    "",
    "- **[[A2]]** Why empty?",
    "",
    "Inline `[[A1]]` code and $[[A1]]$ math stay.",
    "",
    "[[A9]] Unknown number.",
    "",
    "[[A1]](https://x.example) linked marker",
    "",
    "[[pass]] Overall.",
  ].join("\n");

  it("a follow-up paragraph under a marked one gets no chip of its own; a mid-sentence marker is an inline chip", () => {
    const text = ["[[A2]] Look at §3 again.", "", "Question: what would change at 3×3?", "", "In [[A1]] you named recall."].join("\n");
    const { container } = render(<Markdown answerRefs={{ items, onOpen: vi.fn() }}>{text}</Markdown>);
    const chips = screen.getAllByTestId("answer-chip");
    expect(chips.map((c) => c.getAttribute("data-ref"))).toEqual(["2", "1"]);
    const paras = Array.from(container.querySelectorAll("p"));
    expect(paras[1].querySelector("[data-testid=answer-chip]")).toBeNull();
    expect(paras[2].textContent).toMatch(/^In .*you named recall\.$/);
    expect(paras[2].firstChild?.textContent).toBe("In ");
  });

  it("turns markers into chips anywhere text is, never in code, and never shows one raw", () => {
    const onOpen = vi.fn();
    const { container } = render(<Markdown answerRefs={{ items, onOpen }}>{md}</Markdown>);
    const chips = screen.getAllByTestId("answer-chip");
    // the second [[A1]] collapses into the first; the linked one follows a different chip, so it shows
    expect(chips.map((c) => c.getAttribute("data-ref"))).toEqual(["1", "2", "1", "pass"]);
    expect(chips[0].getAttribute("aria-label")).toBe("On your answer to: What problem are the authors solving?");
    expect(container.querySelector("code")?.textContent).toBe("[[A1]]");
    const visible = container.textContent!.replace(container.querySelector("code")!.textContent!, "");
    expect(visible).not.toMatch(/\[\[A9|\[\[A1\]\]\(/);
    expect(container.textContent).toContain("Unknown number.");
    expect(container.querySelector("a")).toBeNull();
    fireEvent.click(chips[1]);
    expect(onOpen).toHaveBeenCalledWith({ kind: "answers", ns: [2] }, expect.anything());
  });

  it("hover shows the learner's current answer; a tap opens it with Show my answer", () => {
    const onOpen = vi.fn();
    render(<Markdown answerRefs={{ items, onOpen }}>{"[[A1]] Holds."}</Markdown>);
    const chip = screen.getByTestId("answer-chip");
    fireEvent.mouseEnter(chip);
    expect(screen.getByTestId("answer-peek").textContent).toContain("Slow region detectors.");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("answer-peek")).toBeNull();
    fireEvent.pointerDown(chip, { pointerType: "touch" });
    fireEvent.click(chip);
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Show my answer"));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("without numbered answers the markers go and no chip shows; without answerRefs nothing changes", () => {
    const { container, unmount } = render(<Markdown answerRefs={{ items: [] }}>{"[[A1]] Holds."}</Markdown>);
    expect(screen.queryByTestId("answer-chip")).toBeNull();
    expect(container.textContent).toBe("Holds.");
    unmount();
    const plain = render(<Markdown>{"[[A1]] Holds."}</Markdown>);
    expect(plain.container.textContent).toBe("[[A1]] Holds.");
  });
});

describe("answer chips: placement, variants and streaming", () => {
  it("a marker in a heading, mid-line, any case or spacing becomes a chip; [[1,2],[3,4]] stays text", () => {
    const { container } = render(<Markdown answerRefs={{ items }}>{"## [[A1]] On the problem\n\nAs said [[ a2 ]] here, and [[A1, A2]] both.\n\nA matrix [[1,2],[3,4]]."}</Markdown>);
    const refs = screen.getAllByTestId("answer-chip").map((c) => c.getAttribute("data-ref"));
    expect(refs).toEqual(["1", "2", "1,2"]);
    expect(container.textContent).toContain("[[1,2],[3,4]]");
    expect(container.textContent).not.toMatch(/\[\[\s*a/i);
  });

  it("a marker split at every character across deltas never shows raw", () => {
    const full = "Good. [[A2]] Where does this come from?";
    for (let i = 1; i <= full.length; i++) {
      const shown = holdBack(full.slice(0, i));
      const { container, unmount } = render(<Markdown answerRefs={{ items }}>{shown}</Markdown>);
      expect(container.textContent).not.toMatch(/\[\[|\[A|\[$/);
      unmount();
    }
  });
});
