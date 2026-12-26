import { beforeEach, describe, expect, it } from "vitest";
import { useReader } from "./store";

describe("the reader's pass review belongs to its paper", () => {
  beforeEach(() => useReader.setState({ passThread: null, passThreadPaper: null, paperId: null, drafts: {}, returnPassThread: null, focusAnswer: null }));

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
    expect(useReader.getState().drafts["th-1"].text).toBe("half a thought");
    useReader.getState().setDraft("th-1", "");
    expect(useReader.getState().drafts["th-1"]).toBeUndefined();
  });

  it("keeps the answer a reply is linked to beside its text (M14b), until both are cleared", () => {
    useReader.getState().setAbout("th-1", "p1.problem");
    useReader.getState().setDraft("th-1", "I disagree");
    expect(useReader.getState().drafts["th-1"]).toEqual({ text: "I disagree", about: "p1.problem" });
    useReader.getState().setDraft("th-1", "");
    expect(useReader.getState().drafts["th-1"]?.about).toBe("p1.problem");
    useReader.getState().setAbout("th-1", null);
    expect(useReader.getState().drafts["th-1"]).toBeUndefined();
  });

  it("Edit answer from a pass review shows the passes with that box and a way back; Back reopens the review", () => {
    useReader.getState().enterPaper(7);
    useReader.getState().openPassThread("th-7", undefined);
    useReader.getState().editAnswer("th-7", "p1.problem");
    let s = useReader.getState();
    expect([s.panel, s.passThread, s.returnPassThread, s.focusAnswer?.key]).toEqual(["passes", null, "th-7", "p1.problem"]);
    useReader.getState().leaveAnswer(true);
    s = useReader.getState();
    expect([s.passThread, s.returnPassThread, s.focusAnswer]).toEqual(["th-7", null, null]);
    // entering another paper drops the way back
    useReader.getState().editAnswer("th-7", "p1.problem");
    useReader.getState().enterPaper(9);
    expect(useReader.getState().returnPassThread).toBeNull();
  });
});
