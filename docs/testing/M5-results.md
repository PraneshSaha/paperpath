# M5 results: Implementation exercises (local)

Run on 2026-12-10 by Claude in a **headed** browser (agent-browser, 1440×900, plus 390 and 1280 px for the
layout checks). The run started from an empty, throwaway `PAPERPATH_HOME` on port 7915, seeded with 60 past
days, using `scripts/scenarios/m5.sh` in the order `S A E W T H D B C L Z O`. Screenshots and the raw
results file (every line, including the failures below) are in `docs/testing/evidence/m5/`. Local paths in
it read `$HOMEDIR`.

## Summary

| | Result |
|---|---|
| Scenario checks | **47 pass, 0 fail** after the reruns below (44 on the Fake planner, 3 live) |
| pytest | 349 passed with `-m ""` (incl. perf). New: 27 runner unit tests (path safety, symlink escape, env hashing and review, scrubbed env, timeout and Stop killing the process group, the JSON reporter, subset determinism, catalog and estimates, PyPI size estimate) and 3 API integration tests (all three levels end to end on real uv venvs, TensorBoard start/stop, nothing-to-implement) |
| vitest | 58 passed (7 new: run summaries, file-tab choice, console trimming, sizes) |
| Playwright | 9 passed (new `zzz-impl`: write L1 → install its env → skeleton fails → answer in Monaco → 6 / 6 → Today) |
| ruff (check and format), mypy, tsc, agent definitions | clean; 14 agents valid |
| Bundles | Shell unchanged (~103 KB gzip). Implement page 9 KB gzip. Monaco is its own lazy chunk (~900 KB gzip JS + 24 KB CSS) with a separate 336 KB editor worker, all served locally |

## Models in the run

| Agent | Provider · model | Runs | Tokens in / out | Avg duration |
|---|---|---|---|---|
| impl_author | Fake planner · planner | 4 (L1, L2 twice, L3) | — | <1 s |
| impl_hint | Fake planner · planner | 5 (2 explains, 3 hints) | — | <1 s |
| impl_author | Claude Code (routed to `impl`, not default) · haiku | 1 | 3,650 / 15,595 | 61 s |
| impl_hint (explain) | Claude Code · haiku | 1 | 3,631 / 992 | 8 s |

The live part made two calls on the subscription.

## What the run showed
- **Validation before you see a level.**
  - L1 was written and then waited for its environment. After Install (28 MB: numpy and pytest) the
    tests passed on the reference solution and failed on the skeleton, and the workspace opened.
  - L2's scripted first draft had a wrong expected value. Validation caught it (the solution failed its
    own test), the author got the pytest output, and the second draft was used (`attempts 2`).
- **Runs.**
  - The skeleton gave 0 / 6 in about 1 s, each failing test with its docstring and
    `NotImplementedError`.
  - The reference answer gave 6 / 6 and "+4". A run that sleeps 60 s was stopped in about a second.
  - A leftover `sleep(60)` in an earlier attempt also hit level 1's 60 s time limit, which reported
    "Stopped at the time limit · 60.0 s".
- **Points.** L1 +4, L2 +3 (half: the solution was shown first), L3 +10. Today's legend read
  "Implementation · 1 level 4" after L1.
- **Level 3.**
  - Its own env (adds tensorboard, 96 MB).
  - The synthetic set's default subset was 400 samples. The picker estimated MNIST at 600 samples as
    "Download 12 MB · subset uses 120 KB (1.00%)" and refused ImageNet ("Attach folder").
  - A 300-sample subset was indexed into `datasets/two-blobs-synthetic/1/subsets/<key>.json`, and asking
    again returned the same subset.
  - Train reached "final accuracy 0.99". TensorBoard served `loss/train` and `accuracy/train` on its own
    port inside the sandboxed iframe, and stopped about 9 s after the page was left (20 s idle limit,
    measured from the last heartbeat).
- **Live (O1–O3).**
  - Claude Code wrote "RoI max pooling onto a fixed 7x7 grid, with backward pass": `roi_pool.py` on
    numpy 2.2.6, so no torch download was needed. It validated on the first draft.
  - Explain on `test_bin_edges_even_split` said what the test expects and which rule from the spec the
    placeholder must implement, without giving code. It stated the spec's bin formula, which is close to
    a hint-3 level of detail; the prompt may need tightening if that keeps happening.

## Bugs found by the run and fixed
| Found | Fix |
|---|---|
| Starting a second run right after one finished was refused ("a run is already going"): the run's row was marked finished a moment before its task ended | A workspace counts as busy only while its task is alive **and** its latest run row is still queued or running; the final log lines are flushed before the change event instead of sleeping |
| The dev fake always took its "retry" branch, so L2's validation failure never happened | It looks for the feedback passage, not the instructions' wording |
| The Implement page showed Read and Quiz as done regardless of the paper | `node_status` from the API drives the stepper |
| The path builder tags `full`, `partial` or `theory`, not `none` | `theory` (or untagged) means nothing to implement: Implement is disabled there with a sentence |
| Monaco 0.58 brings dompurify 3.4.17 (a high-severity advisory) | npm override to dompurify 3.5.1 |
| Files from earlier levels were labelled "· L<3" | "· earlier level" |
| The perf generator's own default runner collided with the `local` runner the migration now seeds, and it gave many exercises the same node | It uses the seeded runner and one exercise per node |
| The Compute screenshot showed the local data folder path | The scenario masks the folder before the screenshot |

## Reruns (script problems, not app problems)
- **T3–T5, first pass.** The `solution` helper used `${0:A:h}` inside a zsh function, which names the
  function rather than the script, so the answer was never typed. T3 also matched a CSS-uppercased label
  case-sensitively. After fixing both, T was rerun.
- **T1–T3, second pass.** The rerun began with the first pass's `sleep(60)` code still in `ops.py`, so the
  tests hit the 60 s limit (a correct result for that code). T now resets the file to the skeleton first,
  and the third pass was clean.
- **H2.** The same uppercase-label match. The hints were right (`HINT 1 OF 3 · CONCEPTUAL | … POINTS AT
  THE LINE | … PARTIAL SNIPPET`); it was re-checked on the same page (`m5.sh H2`).

## Known limits
- No security sandbox, as planned: exercise code runs with your user's permissions, in a fresh folder,
  with no API keys in its environment and a time limit. The UI says so before the first install and on
  every level.
- The download estimate counts only the listed packages' wheels from PyPI, not their dependencies, and it
  isn't fetched in dev mode.
- The katex advisory in `npm audit` predates M5 (it comes from the math renderer, M2).
