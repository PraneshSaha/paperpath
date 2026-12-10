# M3 results: Path builder

Run on 2026-12-10 by Claude in a **headed** browser (agent-browser, 1400×900, plus 390 px and 1280 px
for the layout checks). The final run started from an empty, throwaway `PAPERPATH_HOME` on port 7911
with the synthetic scholarly world, using `scripts/scenarios/m3.sh` in the order `N B F V D E X C P L Z`.
Section `O` ran against its own server on port 7912 on the real OpenAlex route (see
`M3-scenarios.md`). Screenshots and the raw results file are in `docs/testing/evidence/m3/`.

## Summary

| | Result |
|---|---|
| Scenario checks (final clean run + live) | **56 pass, 0 fail** (53 synthetic, 3 live) |
| pytest | 282 collected with `-m ""` (incl. perf), exit 0, including 11 Paths API integration tests, 4 pipeline tests, 6 path-agent tests and the golden eval |
| Golden eval | 5 topics (rcnn, diffusion, gnn, rlhf, nerf) replay offline with network calls refused, under different hash seeds; all invariants hold except one recorded known gap (below) |
| `make perf` | 58 passed |
| vitest | 46 passed (11 new: spine / citation / concept layouts, year-gap compression, title helpers, live step merging, score totals) |
| Playwright | 7 passed (new: topic → build log → draft → remove a paper → finalise → Paths list, on the synthetic world) |
| ruff (check and format), mypy, tsc | clean |
| Bundles (gzip) | Shell JS ~158 KB (M2: ~152; the Paths list, New path form and concept drawer). The path page is its own lazy chunk: 29 KB with dagre and d3-force |

## Models in the run

`agent_runs` at the end of each run:

| Run | Agent | Provider · model | Status | Runs | Tokens in / out | Avg duration |
|---|---|---|---|---|---|---|
| Synthetic | path_intent | Fake planner · planner | ok | 2 | — | <1 s |
| Synthetic | path_concepts | Fake planner · planner | ok | 3 | — | <1 s |
| Synthetic | path_pedagogy | Fake planner · planner | ok / error | 3 / 1 | — | <1 s |
| Synthetic | reader_qa | Fake planner · planner | ok | 1 | — | <1 s |
| Live | path_intent | Claude Code (routed, not default) · haiku | ok | 1 | 1841 / 971 | 6.8 s |
| Live | path_concepts | Claude Code · haiku | ok | 1 | 4417 / 12121 | 51.7 s |
| Live | path_concept_merge | Claude Code · haiku | ok | 1 | 1620 / 635 | 5.8 s |
| Live | path_pedagogy | Claude Code · haiku | ok | 1 | 4360 / 5239 | 23.9 s |

The one pedagogy error is F1's scripted failure. The live build made four calls on the subscription.

## What the live build produced (O3)
"R-CNN", Quick, OpenAlex + Claude Code: seven stages named by the model (Region proposals / R-CNN
detector / Removing the fixed-size input / Fast R-CNN / Learned proposals: Faster R-CNN / Multi-scale
features / Instance segmentation: Mask R-CNN), and a spine of Selective Search → Rich feature
hierarchies (R-CNN) → Spatial pyramid pooling → Fast R-CNN → Faster R-CNN → Feature Pyramid Networks →
Mask R-CNN. Every paper has a note. Screenshots: `O2-live-log.png`, `O3-live-path.png`.

## Problems found and fixed during the runs
- **The build log never showed a step running** in the first B1 check. The synthetic build takes about a
  second, so polling started too late. The check now records step states with a MutationObserver set
  up before the click, and sees every step go running → done in order.
- **The "flaky" dev hook didn't fire.** pydantic-ai puts the system prompt in
  `ModelRequest.instructions`, not in `parts`; the hook now reads both.
- **Stage names repeated "Stage 1: Stage 1: …"** in the dev fakes; they now name stages by concept.
- **"⌨" rendered as a bar** in the graph and detail card (the UI font lacks it); now "code".
- **The citation graph piled papers on top of each other** (one 2005 paper squeezed 2014–2017 into a
  corner). Empty stretches of years are compressed and only spine papers are labelled.
- **The concept map was a tall chain**; a vertical centring force spreads it sideways.
- **A failed build showed its reason twice** (step line and callout); the callout now appears only when
  no step carries the reason.
- **Golden replay asked for requests that weren't recorded.** `expand` ordered reference ids by set
  iteration, which changes between processes. It now ranks by count, then id; replays pass under
  different `PYTHONHASHSEED`s.
- **The recording transport double-decoded gzip bodies**: it kept the `content-encoding` header on
  already-decoded content. Fixed.
- **Playwright**: the new spec added a default provider before the other specs ran (they share one data
  folder), so it is now `z-paths.spec.ts` and runs last.

## Known gaps
- **Test-run timing on this machine**: later background reruns of the suite stalled in
  `test_http_and_clients.py`, whose 429 test really waits ~50 s on the keyless-S2 pacing (it passes in
  50 s in the foreground). Even a plain 150-second shell wait loop overran there, so background
  processes were being throttled; the counted run above finished normally.
- **GNN golden: "How Powerful are Graph Neural Networks?" (GIN) is not on the spine.** OpenAlex stores
  that paper (arXiv 1810.00826, W2894175828, 4,283 citations) under a wrong title, "Formal Semantics for
  Kolmogorov-Arnold Network Representations of Operational Games", so no title search finds it. A
  title-field search fallback was tried and didn't help, so it was removed. The golden test lists this
  as a known gap and fails if it starts passing, so it gets removed then. The S2 route (with a key)
  finds the paper.
- **Downloads in the synthetic world fail after Finalise**: the stubbed world has no PDFs. X2 checks
  that the jobs are queued; M1's fetch path is already covered by its own tests.
- **Stop** is in the UI but not exercised by a scenario: synthetic builds finish in about a second. The
  cancellation path (`JobCancelled` → "Stopped. Retry picks up from the last finished step.") has no
  test or scenario in M3; a slow-build dev hook would let a scenario cover it.
- **OpenAlex's free budget**: re-recording ran into OpenAlex's shared daily budget for keyless clients.
  Fixtures already recorded are unaffected; re-recording later may need an OpenAlex email or key.

## All checks (final run)
| id | result | check | detail |
|---|---|---|---|
| N1 | PASS | no model: the form says why and links to Preferences; Build is disabled | PaperPath New path Today Paths Library Review Preferences NOW READING Nothing yet No AI provider yet live New learning p · build disabled=true |
| N2 | PASS | with a model: the line names it, links to role routing, no subscription pill for an API model | Path builder runs on Fake planner (planner) · change Build path |
| N3 | PASS | tabs Topic / Papers / Folder; depth Quick ~5 / Standard ~12 / Deep 20+ | Topic Papers Folder Topic or question The builder turns this into a topic spec (search query, subtopics, landmark papers) and shows it in th |
| N4 | PASS | side branches on; open problems shown disabled (M6); frontier window 12/24/36, default 24 | branches=true openProblems.disabled=true window=24 |
| N5 | PASS | Papers tab: a library picker and PDF upload | Topic Papers Folder Upload PDFs No papers match. Upload PDFs, or add papers in the Library. These become fixed anchors. The builder walks back to the foundation |
| N6 | PASS | Folder tab: a folder field and a watch option | ~/Papers/detection |
| B1 | PASS | the build log appears right away, with steps arriving live (running, then done) | 10 steps; 10 seen running; done in order: true |
| B2 | PASS | every step done, each with its detail line (intent shows the TopicSpec) | 10 ok · TopicSpec{core: 'region-based object detection' · aliases: two-stage detectors · |
| B3 | PASS | seeds and expand say what was found (landmarks matched, pool size) | 4 of 4 landmarks matched · pool: 20 papers, 48 citation edges |
| B4 | PASS | the header names the model and source; Review draft path + nothing downloaded yet | done · Fake planner · planner · OpenAlex |
| B5 | PASS | a draft queues no downloads | 0 paper_fetch jobs |
| B6 | PASS | Review draft path opens the path page as a draft | /paths/path-ef3b87ca6e48 · draft · 12 nodes |
| F1 | PASS | the failing step is marked, and the reason is a sentence | pedagogy=error · RuntimeError: the dev model dropped the connection (scripted: topic says 'flaky') Retry Steps that already finished with the model are reused, so a re… |
| F2 | PASS | steps before the failure stay done | intent,seeds,expand,score,select,concepts,order |
| F3 | PASS | Retry finishes the build without asking the model again for topic or concepts | intent/concepts runs before: path_concepts=2,path_intent=2 · after: path_concepts=2,path_intent=2 · status draft |
| V1 | PASS | Path view: one node per paper, one band per stage, spine solid and branches dashed | 12 nodes, 4 bands, 6 spine + 5 branch edges |
| V2 | PASS | …the spine reads left to right in path order | 218 < 412 < 606 < 800 < 994 < 1188 < 1382 |
| V3 | PASS | Citation graph: a year axis and node size growing with citations | 7 year ticks (2005–2026), radius rises with citations: true |
| V4 | PASS | Concept map: every concept, prerequisite arrows, all "not yet seen" | 12 concepts, 11 arrows |
| V5 | PASS | List: a row per paper in reading order | 12 rows; first: Histograms of oriented gradients for human detecti |
| D1 | PASS | clicking a node opens its card: stage · spine, title, why / focus, source | STAGE 2 · SPINE · ANCHOR draft Fast R-CNN A. Researcher · Dev Proceedings · 2015 doi:10.5555/dev.a3 WHY READ THIS Dev note: Fast R-CNN build |
| D2 | PASS | score breakdown: five rows with their weights, total = Σ score × weight | Relevance ×0.41 0.89 \| Citations ×0.24 0.91 \| Influence ×0.00 n/a \| Centrality ×0.18 0.35 \| Coverage ×0.18 0.00 · total 0.65 |
| D3 | PASS | influence shows n/a on OpenAlex (no counts there) | Influence ×0.00 n/a |
| D4 | PASS | keyboard: Tab to a node and Enter selects it | focused: Spatial pyramid pooling in deep convolutional networks for v · card: Spatial pyramid pooling in deep convolut |
| D5 | PASS | a concept chip opens the concept card: description, papers, mastery not yet seen | fast r-cnn Details The core idea introduced by “Fast R-CNN”. not yet seen Mastery arrives with quizzes (M4). INTRODUCED BY Fast R-CNN 2015 U |
| D6 | PASS | Read/Quiz/Implement: Quiz and Implement wait for M4/M5; Read waits for finalise | Read: Finalise the path to download stage 1 · Quiz: Quizzes arrive in M4 |
| E1 | PASS | Remove: the paper leaves the graph and is listed under Why weren't these included? | nodes 11; why-not reason: You removed it from the path. |
| E2 | PASS | every why-not entry has a reason sentence | 8 reasons; e.g. The depth budget was full: it scored 0.59, below the last paper picked (0.52); it would ad |
| E3 | PASS | Add as branch puts it back on the path | 12 nodes |
| E4 | PASS | Move to stage: a move the order allows is applied (and pinned) | “Feature pyramid networks for o” → stage 4 · pinned nodes: 1 · a refusal on the way: “Feature pyramid networks for object detection” builds on “You only look once: Uni… |
| E5 | PASS | a move the DAG forbids is refused with the reason | 409 “R-FCN: Object detection via region-based fully convolutional networks” builds on “Fast R-CNN”, which is in stage 2, so it can't come earlier than that. |
| E6 | PASS | Change implementability | impl=theory override=true |
| E7 | PASS | Add paper drawer: search finds pool candidates with their reason | 1 hits; Selective search for object recognition 2013 candidate · The depth budget was full: it sco |
| E8 | PASS | …or by DOI (10.5555/dev.i3): resolved, placed, drawer closes | 13 nodes |
| E9 | PASS | Regenerate stage n adds 2–3 papers to that stage, each with a note | stage 4: 7 → 10 papers |
| X1 | PASS | Finalise: the path is active, stage-1 papers are available, later ones locked | active: 3 available, 13 locked |
| X2 | PASS | …and queues a download for each stage-1 paper not in the library | 3 paper_fetch jobs for 3 stage-1 papers (the synthetic world has no PDFs, so they fail after) |
| X3 | PASS | a locked paper says what unlocks it | Unlocks when you finish stage 1 (quizzes arrive in M4) |
| X4 | PASS | draft-only controls are gone (Remove, Add paper, Regenerate) | ok |
| C1 | PASS | the answer carries a concept chip (histograms oriented), now clickable | histograms oriented <BUTTON> |
| C2 | PASS | …clicking it opens the concept card | histograms oriented Details The core idea introduced by “Histograms of oriented gradients for human  |
| P1 | PASS | cards with status, mini spine and counts; filter counts add up | 2 cards, 2 mini spines · All · 2 Active · 1 Draft · 1 Archived · 0 |
| P2 | PASS | the active path’s spine shows stage-1 papers as open | 2 open of 7 |
| P3 | PASS | Archive moves it to Archived | 1 archived: Flaky R-CNN detection archived 0 / 12 Built from t |
| P4 | PASS | Delete asks inline first | penAlex Delete Keep Deletes the path and its build. Papers stay in your library. |
| P5 | PASS | …then deletes | 1 left |
| L390 | PASS | 390px /paths/new: no sideways page scroll (graphs scroll inside their box) | page 390/390px |
| L390 | PASS | 390px /paths: no sideways page scroll (graphs scroll inside their box) | page 390/390px |
| L390 | PASS | 390px /paths/path-ef3b87ca6e48: no sideways page scroll (graphs scroll inside their box) | page 390/390px |
| L1280 | PASS | 1280px /paths/new: no sideways page scroll (graphs scroll inside their box) | page 1280/1280px |
| L1280 | PASS | 1280px /paths: no sideways page scroll (graphs scroll inside their box) | page 1280/1280px |
| L1280 | PASS | 1280px /paths/path-ef3b87ca6e48: no sideways page scroll (graphs scroll inside their box) | page 1280/1280px |
| Z1 | PASS | no page errors during the run | 0 errors |
| O1 | PASS | routed to Claude Code (not the default): the form shows it with the subscription pill | Path builder runs on Claude Code (haiku)  · default: Fake planner |
| O2 | PASS | live build on OpenAlex with Claude Code finishes a draft | Build log done · Claude Code · haiku · OpenAlex · 10/10 ok |
| O3 | PASS | …the draft has a spine of landmarks, stages named by the model, notes on every paper | Region proposals / R-CNN detector / Removing the fixed-size input / Fast R-CNN / Learned proposals: Faster R-CNN / Multi-scale features / Instance segmentation: Mask R… |
