import { beforeEach, describe, expect, it } from "vitest";
import { useReader } from "./store";

describe("the reader's pass review belongs to its paper", () => {
  beforeEach(() => useReader.setState({ passThread: null, passThreadPaper: null, paperId: null, drafts: {} }));

  it("opening another paper drops a pass review left open in the Passes tab", () => {
    useReader.getState().enterPaper(7);
    useReader.getState().openPassThread("th-7", undefined);
    useReader.getState().enterPaper(9);
    expect(useReader.getState().passThread).toBeNull();
  });

  it("a review opened for a paper (Open in the reader) survives that paper's reader opening", () => {
    useReader.getState().enterPaper(3);
    useReader.getState().openPassThread("th-7", undefined, 7);
    useReader.getState().enterPaper(7);
    expect(useReader.getState().passThread).toBe("th-7");
  });

  it("keeps a thread's unsent text, and clears it once sent", () => {
    useReader.getState().setDraft("th-1", "half a thought");
    expect(useReader.getState().drafts["th-1"]).toBe("half a thought");
    useReader.getState().setDraft("th-1", "");
    expect(useReader.getState().drafts["th-1"]).toBeUndefined();
  });
});
