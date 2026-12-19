import { describe, expect, it } from "vitest";
import { moveTarget, newCellId } from "./notebooks";

describe("moveTarget", () => {
  const ids = ["a", "b", "c"];
  it("moves a cell up or down to the id it goes after (null: first)", () => {
    expect(moveTarget(ids, "b", -1)).toBeNull();
    expect(moveTarget(ids, "c", -1)).toBe("a");
    expect(moveTarget(ids, "a", 1)).toBe("b");
    expect(moveTarget(ids, "b", 1)).toBe("c");
  });
  it("can't move past either end or an unknown cell", () => {
    expect(moveTarget(ids, "a", -1)).toBeUndefined();
    expect(moveTarget(ids, "c", 1)).toBeUndefined();
    expect(moveTarget(ids, "x", 1)).toBeUndefined();
  });
});

it("cell ids fit nbformat's rule", () => {
  for (let i = 0; i < 50; i++) expect(newCellId()).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
});
