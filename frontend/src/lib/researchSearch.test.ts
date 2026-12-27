import { describe, expect, it } from "vitest";
import { researchSearch } from "./researchSearch";

describe("researchSearch", () => {
  it("keeps a well-formed graph id and scope=line only with it", () => {
    expect(researchSearch({ view: "journal", graph: "exp-0123456789ab", scope: "line" })).toEqual({ view: "journal", graph: "exp-0123456789ab", scope: "line" });
    expect(researchSearch({ scope: "line" }).scope).toBeUndefined();
  });
  it("drops odd values", () => {
    const s = researchSearch({ view: "nope", graph: "exp-XYZ", scope: "all", answers: "2" });
    expect(s).toEqual({});
    expect(researchSearch({ graph: "exp-0123456789ab<script>" }).graph).toBeUndefined();
  });
});
