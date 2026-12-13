import { describe, expect, it } from "vitest";
import { STATUS_LABEL, type PaperItem } from "../../lib/library";
import { slugTag } from "../prefs/ReaderPrefs";
import { importSummary } from "./Library";
import { statusText } from "./PaperRow";

const base: PaperItem = {
  id: 1, title: "T", year: 2015, venue: null, authors: [], arxiv_id: null, doi: null, citation_count: null, added_at: "", status: "unread",
  file: { id: 1, parse_status: "parsed", parse_error: null, identify_status: "confirmed", page_count: 10, source: "upload" },
  progress: null,
};

describe("statusText", () => {
  const prog = (last_page: number) => ({ last_page, max_page: last_page, active_seconds: 0, finished: false });
  const attn = (f: Partial<NonNullable<PaperItem["file"]>>) => statusText({ ...base, status: "attention", file: { ...base.file!, ...f } });

  it("shows the 1-based page you're on out of the PDF's page count", () => {
    // last_page is 0-based on the server; the row shows it 1-based
    expect(statusText({ ...base, status: "reading", progress: prog(3) })).toMatch(/\b4\/10\b/);
    expect(statusText({ ...base, status: "reading", progress: prog(0) })).toMatch(/\b1\/10\b/);
    expect(statusText({ ...base, status: "reading", progress: prog(9) })).toMatch(/\b10\/10\b/);
  });
  it("falls back to the plain status label when there is no page count or no progress", () => {
    expect(statusText({ ...base, status: "reading", progress: prog(3), file: { ...base.file!, page_count: null } })).toBe(STATUS_LABEL.reading);
    expect(statusText({ ...base, status: "reading" })).toBe(STATUS_LABEL.reading);
    expect(statusText(base)).toBe(STATUS_LABEL.unread);
    expect(statusText({ ...base, status: "metadata", file: null })).toBe(STATUS_LABEL.metadata);
  });
  it("names the specific problem for each attention cause, a failed parse winning over identification", () => {
    const failed = attn({ parse_status: "failed" });
    const missing = attn({ parse_status: "missing" });
    const confirm = attn({ identify_status: "needs_confirm" });
    expect(new Set([failed, missing, confirm, STATUS_LABEL.attention]).size).toBe(4);
    expect(attn({ parse_status: "failed", identify_status: "needs_confirm" })).toBe(failed);
    // attention with nothing specific wrong (or no file) is the generic label
    expect(attn({})).toBe(STATUS_LABEL.attention);
    expect(statusText({ ...base, status: "attention", file: null })).toBe(STATUS_LABEL.attention);
    // a non-attention paper never shows a file problem
    expect(statusText({ ...base, status: "unread", file: { ...base.file!, parse_status: "failed" } })).toBe(STATUS_LABEL.unread);
  });
});

describe("importSummary", () => {
  const imp = (n: number, dup: boolean) => Array.from({ length: n }, (_, i) => ({ file_id: i, paper_id: i, duplicate: dup, title: `p${i}` }));
  const errs = (n: number) => Array.from({ length: n }, (_, i) => ({ name: `x${i}.pdf`, error: "not a PDF" }));
  const parts = (s: string) => s.split(" · ");

  it("reports new, duplicate and skipped counts as separate parts, in that order", () => {
    const p = parts(importSummary({ imported: [...imp(3, false), ...imp(2, true)], errors: errs(4), jobs: [] }));
    expect(p).toHaveLength(3);
    expect(p[0]).toMatch(/\b3\b/);
    expect(p[1]).toMatch(/\b2\b/);
    expect(p[2]).toMatch(/\b4\b/);
  });
  it("omits parts with a zero count, and pluralises only above one", () => {
    expect(parts(importSummary({ imported: imp(1, false), errors: [], jobs: [] }))).toHaveLength(1);
    expect(importSummary({ imported: imp(1, false), errors: [], jobs: [] })).toMatch(/\bpaper$/);
    expect(importSummary({ imported: imp(2, false), errors: [], jobs: [] })).toMatch(/\bpapers$/);
    // all duplicates: nothing new, but the duplicates are still counted
    const allDup = parts(importSummary({ imported: imp(2, true), errors: [], jobs: [] }));
    expect(allDup).toHaveLength(2);
    expect(allDup[0]).toBe(importSummary({ imported: [], errors: [], jobs: [] }));
    expect(allDup[1]).toMatch(/\b2\b/);
  });
});

describe("slugTag", () => {
  it("makes valid, unique tag ids", () => {
    expect(slugTag("Key idea!", new Set())).toBe("key-idea");
    expect(slugTag("tag", new Set(["tag"]))).toBe("tag-2");
    expect(slugTag("42", new Set())).toBe("t-42");
  });
});
