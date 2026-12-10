# M3 scenarios: Path builder

Run by Claude in a **headed** browser (agent-browser) on a throwaway home, through
`scripts/scenarios/m3.sh <section>`. Real clicks, keys and selects drive the UI; checks read the page,
the API and the database. Results go to `docs/testing/M3-results.md`.

**Setup**
- A fresh `PAPERPATH_HOME`, dev mode, test keyring, port 7911, with `PAPERPATH_SCHOLAR=synthetic`: the
  path builder reads a stubbed scholarly world (`pathbuilder/devworld.py`: 25 papers, a real-title
  detection lineage, two recent papers dated relative to today, a survey, two off-topic papers, and one
  abstract carrying a prompt injection). Nothing leaves the machine.
- **Fake planner**: the dev `test` provider. Its path-builder answers are scripted
  (`llm/dev_fakes.py`), so the checks are deterministic. Two dev-only hooks:
  - a topic containing "flaky" makes the pedagogy pass fail **once**, to show failure and resume;
  - an Ask question containing "concept: <name>" cites that concept, to exercise the concept chip.
- **Live (section O)**: its own server on port 7912 *without* the synthetic world, so the real OpenAlex
  route. **Claude Code** (`haiku`) is added and routed to the `path_builder` role only; Fake planner
  stays the default. One Quick build: four model calls on the user's subscription.
- No API keys are entered.

Sections run in order: `N B F V D E X C P L Z`, then `O`. Each check is `ID — what — how it's judged`.

## N. New path form
| id | check |
|---|---|
| N1 | With no model, the form says "The path builder needs an AI model", links to Preferences → AI providers, and Build is disabled |
| N2 | With a model, the line names it ("Path builder runs on Fake planner (planner)") and links to role routing; no subscription pill for an API model |
| N3 | Topic / Papers / Folder tabs; depth Quick ~5 / Standard ~12 / Deep 20+ |
| N4 | Side branches on by default; "End with open problems" shown disabled (M6); frontier window 12/24/36, default 24 |
| N5 | Papers tab: a library picker and Upload PDFs |
| N6 | Folder tab: a folder field and a watch option |

## B. Build log
| id | check |
|---|---|
| B1 | The log appears at once; a MutationObserver started before the click sees steps go running → done, all ten in order |
| B2 | Every step done with a detail line; intent's is the TopicSpec |
| B3 | Seeds say "4 of 4 landmarks matched" with ✓ lines; expand gives the pool size and citation edges |
| B4 | The header names model and source; "Review draft path" and "Nothing is downloaded until you finalise" |
| B5 | A draft queues no `paper_fetch` jobs (DB) |
| B6 | Review draft path opens `/paths/<id>` as a draft, one graph node per paper |

## F. Failure and resume
| id | check |
|---|---|
| F1 | A "flaky" build fails at the pedagogy step; that step is marked error with its sentence; Retry is offered |
| F2 | The seven steps before it stay done |
| F3 | Retry finishes the draft without re-asking the model for topic or concepts (`agent_runs` counts unchanged) |

## V. Views
| id | check |
|---|---|
| V1 | Path: one node per paper, one band per stage, spine edges solid, branch edges dashed |
| V2 | The spine reads left to right in path order |
| V3 | Citation graph: a year axis, node radius rising with citations |
| V4 | Concept map: every concept, one arrow per prerequisite edge, "not yet seen" |
| V5 | List: a row per paper in reading order |

## D. Detail card
| id | check |
|---|---|
| D1 | Clicking a node opens its card: stage · spine, title, why / focus, source |
| D2 | Five score rows with weights; the total shown equals Σ score × weight |
| D3 | Influence shows n/a ×0.00 on OpenAlex |
| D4 | Keyboard: Tab to a node, Enter selects it |
| D5 | A concept chip opens the concept card (description, papers, "not yet seen", On your paths) |
| D6 | Read waits for finalise; Quiz and Implement are disabled and name M4 / M5 |

## E. Draft edits
| id | check |
|---|---|
| E1 | Remove a branch paper: it leaves the graph and appears under "Why weren't these included?" ("You removed it from the path.") |
| E2 | Every why-not entry has a reason sentence |
| E3 | Add as branch puts it back |
| E4 | Move to stage, through the select: a move the order allows is applied and pinned (refusals on the way are recorded) |
| E5 | A move the DAG forbids is refused (409) with a sentence naming both papers |
| E6 | Change implementability through the menu |
| E7 | The Add paper drawer finds pool candidates by title, with their reason |
| E8 | Add by DOI resolves the paper and places it |
| E9 | "Regenerate stage n with more depth" adds 2–3 papers to that stage, each with a note |

## X. Finalise
| id | check |
|---|---|
| X1 | Finalise: status active, stage-1 papers available, the rest locked, banner gone |
| X2 | One `paper_fetch` job per stage-1 paper not in the library |
| X3 | A locked paper says what unlocks it |
| X4 | Draft-only controls are gone |

## C. Concept chip from Ask
| id | check |
|---|---|
| C1 | An Ask answer about a concept on the path carries a concept chip, now a button |
| C2 | Clicking it opens the concept card |

## P. Paths list
| id | check |
|---|---|
| P1 | A card per path with status and mini spine; filter counts (All / Active / Draft / Archived) add up |
| P2 | The active path's mini spine shows stage-1 papers as open |
| P3 | Archive moves a path to Archived |
| P4 | Delete asks inline first, saying papers stay in the library |
| P5 | …then deletes |

## L. Layout
| id | check |
|---|---|
| L390, L1280 | New path, Paths and the path page: no sideways page scroll at 390 px and 1280 px (graphs scroll inside their box) |

## Z. Page errors
| id | check |
|---|---|
| Z1 | No page errors during the run |

## O. Live: OpenAlex + Claude Code
| id | check |
|---|---|
| O1 | Routed to Claude Code (not default): the form names it with the subscription pill |
| O2 | A Quick build of "R-CNN" on OpenAlex finishes all ten steps |
| O3 | The draft's spine holds the landmarks; stages are named by the model; every paper has a note |
