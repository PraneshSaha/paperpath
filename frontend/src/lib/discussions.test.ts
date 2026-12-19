import { describe, expect, it } from "vitest";
import { mentionQuery } from "../components/ai/composer";
import { addressed, fmtTokens, turnsFor } from "./discussions";

const M = [
  { handle: "skeptic", deleted_at: null },
  { handle: "methodologist", deleted_at: null },
  { handle: "gone", deleted_at: "2026-12-19" },
];

describe("who a message goes to", () => {
  it("is everyone without a mention, or with @all", () => {
    expect(addressed("what now?", M).to).toEqual(["skeptic", "methodologist"]);
    expect(addressed("@all go", M).to).toEqual(["skeptic", "methodologist"]);
  });
  it("is the mentioned members, in member order; others are flagged", () => {
    expect(addressed("@methodologist then @Skeptic", M).to).toEqual(["skeptic", "methodologist"]);
    expect(addressed("@scout?", M)).toEqual({ to: [], unknown: ["scout"] });
    expect(addressed("@gone", M).unknown).toEqual(["gone"]);
    expect(addressed("me@skeptic.org", M).to).toEqual(["skeptic", "methodologist"]);
  });
  it("counts turns with rounds, capped at 12", () => {
    expect(turnsFor(2, 2)).toBe(4);
    expect(turnsFor(6, 3)).toBe(12);
  });
  it("formats tokens", () => {
    expect(fmtTokens(950)).toBe("950");
    expect(fmtTokens(41_200)).toBe("41.2k");
    expect(fmtTokens(300_000)).toBe("300k");
  });
});

describe("the @ being typed", () => {
  it("is found just before the caret", () => {
    expect(mentionQuery("hi @Me", 6)).toBe("me");
    expect(mentionQuery("hi @", 4)).toBe("");
    expect(mentionQuery("a@b", 3)).toBeNull();
    expect(mentionQuery("@sk and more", 12)).toBeNull();
  });
});
