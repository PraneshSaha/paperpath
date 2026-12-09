# M1 results: Library and Reader

Run on 2026-12-02 by Claude in a **headed** browser (agent-browser, 1400×900, plus 390 px and 1280 px
for layout checks). Each run started from an empty, throwaway `PAPERPATH_HOME` on port 7911, using
`scripts/scenarios/m1.sh` in the order `L0 I L N X W R8 W5 P R H C E V`. Screenshots are in
`docs/testing/evidence/m1/`.

## Summary

| | Result |
|---|---|
| Scenario checks (final clean run) | **69 pass, 6 fail.** All 6 failures are arXiv answering `403 Forbidden` (see below) |
| arXiv rerun, 2026-12-09 | **All 6 now pass.** Sections L0 I L N X were rerun on a fresh home: 22 passed in the script; the duplicate add passed by hand after a script fix (see below) |
| Same checks, the run before | X1–X3 and N3 passed against live arXiv. Clearing the search box failed in that run (L4/L5), and C2 failed |
| pytest | 174 passed |
| `make perf` | 58 passed |
| vitest | 31 passed |
| Playwright | 5 passed |
| ruff (check and format), mypy, tsc | clean |
| Shell bundle | ~152 KB gzip. The Reader and pdf.js load lazily (Reader 12 KB, pdf.js 134 KB, viewer 52 KB) |

**The arXiv failures are outside PaperPath.** During the last two runs, `export.arxiv.org` began answering
`403 Forbidden` to every request from this machine, including a plain `curl` sent outside the app.
This came after roughly ten scenario runs that day, each making arXiv calls. The checks affected are:
- N3, identify by arXiv id;
- X1, search;
- X2, add and download;
- X3, add by id, and the duplicate add.

The earlier run passed them all against the same code, with these results:
- X1: 20 results.
- X2: DC-SPP-YOLO downloaded, then parsed, 24 pages.
- X3: R-CNN added by id, and adding it again said "Already in your library".
- N3: the paper was renamed to Fast R-CNN · 2015.

The 403s did turn up one real bug, fixed below: the error message showed `(HttpError)`. The fixed
message was checked in the headed browser (`X1-arxiv-refused.png`).

### arXiv rerun (2026-12-09)
arXiv answered `200` again a week later. Sections `S L0 I L N X` were rerun headed on a fresh home,
because N and X depend on the imported papers. All checks pass, including the six that had failed (22 in the script, the duplicate add by hand):
- N3: renamed to Fast R-CNN · 2015.
- X1: 20 results.
- X2: DC-SPP-YOLO added, downloaded and parsed, 24 pages.
- X3: pasting 1311.2524 turns the button into "Add" and adds it; adding it again says "Already in your
  library".

The duplicate-add check first came back empty. The script pressed Enter again while the first add was
still finishing, so no second request went out. Re-entering the id by hand showed the toast, so the
app is fine. The script now waits for the first add and types the id again before pressing Enter.

Screenshots: `N3-identified-rerun.png`, `X1-arxiv-rerun.png`, `X2-parsed-rerun.png`.

## Results by group (final run)

| Group | Pass | Notes |
|---|---|---|
| L0 empty library | 3/3 | |
| I import | 6/6 | 4 files, live progress, duplicate drop, non-PDF refused, folder import |
| L list | 4/4 | Search, "No papers match.", counts (All 4 · Unread 3 · Needs attention 1), Title A–Z |
| N identification | 3/4 | N3: arXiv 403 |
| X arXiv | 1/6 | arXiv 403. The only pass is X3a, which runs locally (a pasted id turns the button into "Add") |
| W watched folder | 9/9 | Folder files are unchanged byte for byte (sha256 and mtime). Removed papers stay removed after a rescan |
| R8 rotated page | 2/2 | 4/4 text spans are vertical. A highlight stores the right words |
| P parsing failures | 3/3 | Readable failure plus Retry. A restart in the middle of a parse resumes and finishes |
| R reader | 13/13 | Pages, zoom, find, themes survive a reload, the reader reopens on the last page, the outline jumps |
| H annotations | 12/12 | Highlight with tag 3 stores the exact quote; note plus margin icon; area PNG crop; retag; delete confirm; everything survives a reload; re-anchoring to v2 orphans only the method note |
| C citations | 4/4 | Reference card, Look it up (OpenAlex), marker click jumps to page 3, author-year boxes |
| E export | 2/2 | The exported file is a valid PDF, and its annotations read back |
| V layout and errors | 7/7 | No sideways scroll at 390 px; 34 px toolbar and 28 px row controls; 0 uncaught page errors |

## Bugs found and fixed during the runs

**Product**
1. **A search with no hits looked like an empty library.** The page showed "Your library is empty"
   and hid the filters. Now the empty state appears only when no search is active.
2. **Unidentified papers flooded "Needs attention".** Now only failures and "Is this…?" papers count.
   Unidentified papers show a quiet "Not identified" pill.
3. **Text on rotated pages couldn't be highlighted.** The rect filter dropped vertical lines. It now
   filters on line thickness.
4. **Note put focus on a tag button, not the text box.** Popover now focuses a `data-autofocus` child
   first; the textarea of a new note has one.
5. **The reader header squeezed the title to "Gri…".** The header now has two rows.
6. **The panel's last tab was clipped.** The panel is now 340 px wide, with tighter tab padding.
7. **The theme reset on reload.** The toolbar theme is now saved to settings.
8. **Long titles in the Identify drawer pushed buttons out of line.** Candidates now use a grid.
9. **Copy fixes.** Fixed "1 pages", and removed a trailing space in the citation aria-label.
10. **Clicking a citation marker sometimes did nothing.** Two causes:
    - On every render, the overlay layers were re-inserted into the page, which dropped the click
      under the pointer. Layers now move only when they're missing or out of place.
    - A mouse click focused the marker, and focus opened the card. Closing the card then returned
      focus and scrolled the page back. Now only keyboard focus (`:focus-visible`) opens the card,
      and focus returns with `preventScroll`.
11. **Errors from arXiv, OpenAlex or Semantic Scholar showed Python class names**, e.g.
    "arXiv didn't answer (HttpError)". New `unreachable_message()` (`ingest/http.py`) turns them into
    plain sentences. Example: "arXiv refused the request (it may be limiting requests from this
    computer). Try again later." Separate wording covers 429, 5xx and no connection. Unit test:
    `tests/backend/unit/test_unreachable_message.py`.

**Harness** (no change to the app)
- Playwright's `hasText` matched case-insensitively, so it now uses a regex.
- Fixture titles collide, so papers are picked by id.
- Folder upload passes the folder path.
- Clearing the search uses a real keystroke, because `fill ""` fires no input event.
- C2 uses agent-browser's `click`, because its low-level mouse down/up sends no click event.
- Long in-page waits could time out the agent-browser daemon ("os error 35") and leave a blank tab.
  Waits now poll from the shell, are capped at 20 s, and a timed-out check re-opens its page and
  retries. No retries were needed in the final run.

## Notes
- The fixture papers are fictional, so OpenAlex can't identify them. "Not identified" and "Is this…?"
  are the expected results for them.
- Network use per run:
  - arXiv: one search and up to 3 PDFs.
  - OpenAlex: identification and citation lookups.
  - FastEmbed: the model downloads once.
- Job logs and diagnostics outside the Library and Reader still include exception class names:
  `paperpath doctor`, provider tests, and a job's step log. That is intended for now, because those
  views are for debugging. Revisit if they show up in user-facing UI.
- Still open from M0: Spike B golden runs and F3 need a Semantic Scholar API key.
