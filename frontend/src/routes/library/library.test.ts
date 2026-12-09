import { describe, expect, it } from "vitest";
import type { PaperItem } from "../../lib/library";
import { slugTag } from "../prefs/ReaderPrefs";
import { importSummary } from "./Library";
import { statusText } from "./PaperRow";

const base: PaperItem = {
  id: 1, title: "T", year: 2015, venue: null, authors: [], arxiv_id: null, doi: null, citation_count: null, added_at: "", status: "unread",
  file: { id: 1, parse_status: "parsed", parse_error: null, identify_status: "confirmed", page_count: 10, source: "upload" },
  progress: null,
};

describe("statusText", () => {
  it("says what needs attention, and where you are", () => {
    expect(statusText(base)).toBe("Unread");
    expect(statusText({ ...base, status: "reading", progress: { last_page: 3, max_page: 3, active_seconds: 0, finished: false } })).toBe("Reading · p. 4/10");
    expect(statusText({ ...base, status: "attention", file: { ...base.file!, parse_status: "failed" } })).toBe("Couldn't read this PDF");
    expect(statusText({ ...base, status: "attention", file: { ...base.file!, identify_status: "needs_confirm" } })).toBe("Is this the right paper?");
    expect(statusText({ ...base, status: "metadata", file: null })).toBe("No PDF yet");
  });
});

describe("importSummary", () => {
  it("counts new, duplicate and skipped files", () => {
    expect(
      importSummary({
        imported: [
          { file_id: 1, paper_id: 1, duplicate: false, title: "a" },
          { file_id: 2, paper_id: 2, duplicate: true, title: "b" },
        ],
        errors: [{ name: "x.pdf", error: "not a PDF" }],
        jobs: [],
      }),
    ).toBe("Added 1 paper · 1 already in your library · 1 skipped");
    expect(importSummary({ imported: [], errors: [], jobs: [] })).toBe("Nothing new added");
  });
});

describe("slugTag", () => {
  it("makes valid, unique tag ids", () => {
    expect(slugTag("Key idea!", new Set())).toBe("key-idea");
    expect(slugTag("tag", new Set(["tag"]))).toBe("tag-2");
    expect(slugTag("42", new Set())).toBe("t-42");
  });
});
