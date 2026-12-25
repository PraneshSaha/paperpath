import { describe, expect, it } from "vitest";
import { passesSearch } from "./passesSearch";

describe("the wide passes view's URL", () => {
  it("keeps a pass review's thread and the pass it reviews", () => {
    expect(passesSearch({ path: "path-1", pass: "5", thread: "th-ab12", about: "5" })).toEqual({ path: "path-1", pass: 5, thread: "th-ab12", about: 5 });
  });
  it("drops what can't be a pass or a thread", () => {
    expect(passesSearch({ pass: 9, about: "0", thread: "" })).toEqual({});
    expect(passesSearch({ thread: 42, about: "x" })).toEqual({});
  });
  it("caps an overlong thread id rather than passing it on", () => {
    expect(passesSearch({ thread: "t".repeat(200) }).thread).toHaveLength(64);
  });
  it("keeps an answer chip's number (M14) and drops one that can't be", () => {
    expect(passesSearch({ pass: "1", thread: "th-1", answer_n: "3" }).answer_n).toBe(3);
    expect(passesSearch({ answer_n: "0" })).toEqual({});
    expect(passesSearch({ answer_n: "2.5" })).toEqual({});
  });
});
