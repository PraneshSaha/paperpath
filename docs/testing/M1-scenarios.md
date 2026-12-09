# M1 scenarios: Library and Reader

Run by Claude in a **headed** browser (agent-browser) on a throwaway home, through
`scripts/scenarios/m1.sh <section>`. Real clicks, keys and drags drive the UI; checks read the page and
the API. Results go to `docs/testing/M1-results.md`.

**Setup**
- A fresh `PAPERPATH_HOME`, dev mode, test keyring, port 7911.
- Fixture PDFs come from `tests/backend/fixtures/pdfs/make_pdfs.py`. They are fictional papers, so
  OpenAlex can't identify them; that is expected and exercises the "Not identified" and "Is this…?" paths.
- Network use:
  - real arXiv: one search, plus at most 3 PDFs;
  - real OpenAlex: identification and citation lookups.
- Embeddings run with FastEmbed (the default; the model downloads once).

Sections run in order: `L0 I L N X W R8 W5 P R H C E V` (R8 uses the watched copy of the rotated fixture, so it runs before W5 removes it). Each check is `ID — what — how it's judged`.

## L0. Empty library
| id | check |
|---|---|
| L1 | The Library route is live (no "Coming in M1"). The empty state offers Search arXiv, Import PDFs and Watch a folder |
| L2 | The Add papers menu opens with 4 entries; arrow keys move; Esc closes it and focus returns to the button |

## I. Import
| id | check |
|---|---|
| I1 | Importing 4 fixture PDFs through the file picker shows the toast "Added 4 papers" and 4 rows |
| I2 | The rows show live parse progress (a ProgressPill), then all reach a parsed state with a page count, without a reload |
| I3 | Dropping a PDF that is already in the library onto the page reports "already in your library"; the row count is unchanged |
| I4 | A file that isn't a PDF (renamed .txt) is refused with a readable reason |
| I5 | Import a folder (folder picker): only the PDFs are taken, and a duplicate inside it is reported, not re-added |

## L. Library list
| id | check |
|---|---|
| L3 | Search "pooling" narrows the list; nonsense text shows "No papers match." |
| L4 | The status filter shows counts. "Needs attention" lists only papers that need you (a failure or "Is this…?") |
| L5 | Sort Title A–Z orders the rows alphabetically |

## N. Identification
| id | check |
|---|---|
| N1 | A "needs_confirm" paper's row says "Is this the right paper?". Its drawer lists candidates with % match and "This one" buttons in one aligned column |
| N2 | "Keep it as is" removes it from Needs attention |
| N3 | Identify by arXiv id (1504.08083) from the drawer: the row's title becomes "Fast R-CNN" and its year 2015 |

## X. arXiv
| id | check |
|---|---|
| X1 | Add papers → Search arXiv → "spatial pyramid pooling" returns results with titles, authors and ids |
| X2 | Adding a result shows "Added: downloading the PDF"; its row moves through downloading → parsing → parsed |
| X3 | Pasting an arXiv id (1311.2524) adds it directly; adding it again says "Already in your library" |

## W. Watched folder
| id | check |
|---|---|
| W1 | Preferences → Library: watch a folder holding rotated.pdf. It's listed with 1 paper, and the Library row has a "watched folder" pill |
| W2 | A new PDF copied into the folder while the app runs appears in the Library within 15 s |
| W3 | The watched files are byte-for-byte unchanged (same sha256 and mtime) after parsing |
| W4 | Deleting a file from the folder marks its row "File missing"; its notes are kept |
| W5 | Removing a watched paper from the Library leaves the file on disk; a rescan doesn't re-add it |

## P. Parsing failures
| id | check |
|---|---|
| P1 | A corrupt PDF (a %PDF header and garbage after it) ends as "Couldn't read this PDF", with a plain-sentence error and a Retry button |
| P2 | Retry re-runs the job and ends in the same readable state, with no stack trace or exception class name |
| P3 | Restart mid-parse: import a PDF, stop the server during the parse, then start it again. The job resumes and the paper is parsed |

## R. Reader
| id | check |
|---|---|
| R1 | Read opens `/read/:id` and lazy-loads pdf.js; the pages render with a text layer; "1 / 3" is shown |
| R2 | `j`/`k` and the arrow buttons change the page; the page box follows; typing a page number and pressing Enter jumps there |
| R3 | Zoom in and out change the %, and Fit width restores it |
| R4 | `/` focuses Find; "grid" reports a match count; Enter steps through the matches |
| R5 | The Sepia and Dark themes change the page backdrop and filter, the choice survives a reload, and highlights keep their colour |
| R6 | Leaving on page 2 and reopening the paper opens on page 2 |
| R7 | The Outline tab lists the sections; clicking one jumps to its page. Threads, Concepts and Path context are disabled (M2/M3) |
| R8 | The rotated fixture renders its rotated page 2, and selecting text there produces a highlight on the right words |

## H. Highlights, notes, areas
| id | check |
|---|---|
| H1 | Drag-selecting text opens the selection menu: Highlight `h`, Note `n`, Copy, and disabled Explain/Ask (M2) and Add to review (M4). Key `3` highlights with tag 3 ("Method"). The stored quote equals the selected text |
| H2 | Key `n` on a selection opens a note editor. A saved note shows a margin icon on the page and ✎ text in Notes |
| H3 | The area tool (`a`) drag saves an area with a PNG crop, shown in the card and in Notes |
| H4 | Clicking a highlight opens its card; changing the tag recolours it; Delete asks first, then removes it |
| H5 | Reload: everything persists. The Notes list jumps to an annotation when clicked (it flashes) |
| H6 | Re-anchoring: the paper's PDF is replaced with v2 (changed method paragraph). Highlights outside it survive in place, and the method highlight shows under "Not found in this version" with its note |

## C. Citations
| id | check |
|---|---|
| C1 | Hovering a numeric marker [1] opens a card with the reference (title and raw text), plus disabled Add to path (M3) and Ask how it relates (M2) |
| C2 | Clicking a marker scrolls to the reference list page |
| C3 | "Look it up" queries OpenAlex on demand and shows either a paper (citations and year) or "No match found" (never an error) |
| C4 | The author-year fixture has citation boxes on its "(Author, Year)" mentions |

## E. Export
| id | check |
|---|---|
| E1 | Export → "Exported N annotations", and a Download link appears |
| E2 | The downloaded file is a valid PDF whose annotations read back (highlight/text/square counts match) |

## V. Layout and errors
| id | check |
|---|---|
| V1 | At 390 px, the Library, its drawer, Preferences → Library/Reader and the Reader have no sideways page scroll; the Reader panel overlays the page |
| V2 | At 1280 px, the Library toolbar's search, sort and Add button share one height (34 px), and row actions share one height (28 px) |
| V3 | No uncaught page errors across the run |
