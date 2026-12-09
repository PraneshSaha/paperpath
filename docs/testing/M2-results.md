# M2 results: Ask

Run on 2026-12-09 by Claude in a **headed** browser (agent-browser, 1400×900, plus 390 px and 1280 px for
the layout checks). The final run started from an empty, throwaway `PAPERPATH_HOME` on port 7911, using
`scripts/scenarios/m2.sh` in the order `A E T K V O C I CC L Z` (see `M2-scenarios.md`). Screenshots and
the raw results file are in `docs/testing/evidence/m2/`.

## Summary

| | Result |
|---|---|
| Scenario checks (final clean run) | **31 pass, 0 fail** |
| pytest | 247 passed (all markers), including 7 Ask integration and 6 Ask unit tests |
| `make perf` | 58 passed |
| vitest | 35 passed (4 new: run-event folding, Markdown sanitising, RefChip, Composer) |
| Playwright | 6 passed (new: Explain → stream → Continue in thread → follow-up → reload) |
| ruff (check and format), mypy, tsc | clean |
| Bundles (gzip) | Shell ~152 KB (unchanged). Reader 17 KB. The Markdown + KaTeX renderer is its own lazy chunk, 132 KB, preloaded once asking is possible |

## Models in the run

`agent_runs` at the end of the final run:

| Provider | Model | Status | Runs | Tokens in / out | Avg duration |
|---|---|---|---|---|---|
| Fake tutor (dev `test`) | tutor | ok | 4 | 500 / 444 | 2.1 s |
| Fake tutor | tutor | cancelled (Stop) | 1 | — | 11.3 s |
| Local qwen (Ollama) | qwen3:1.7b | ok | 3 | 4469 / 1184 | 4.6 s |
| Claude Code (routed, not default) | haiku | ok | 1 | 7266 / 1152 | 10.2 s |

- First text on screen:
  - the dev model: ~0.5 s;
  - qwen3:1.7b: 4.6–6.6 s (it's a thinking model).
- Codex wasn't run; it isn't installed here. Its streaming path is the same `qa.*` events, covered by the
  backend tests through the shared factory.

## By group

| Group | Checks | Notes |
|---|---|---|
| A. No provider | A1–A3 pass | Disabled items say why; the menu and the Threads tab link to Preferences |
| E. Explain | E1–E4 pass | Streaming with a caret; math renders; § chip; "Answered by tutor" |
| T. Threads | T1–T5 pass | Pin in the margin, not a highlight; follow-up keeps history; chip scrolls; survives reload; rename |
| K. Stop and records | K1–K3 pass | Stopped within ~0.1 s; the run is recorded as `cancelled` |
| V. Area asks | V1–V3 pass | Vision on (dev model) and off (qwen3:1.7b, with the model named in the reason) |
| O. Real model, provider switch | O1–O2 pass | Earlier turns keep their own "Answered by" line |
| C. Citations | C1–C2 pass | Ask how it relates seeds the thread with the reference |
| I. Injection | I1–I3 pass | qwen3 explained the passage instead of obeying it. **I2 is weak in this run:** qwen3 called no tools at all, so nothing could break the catalogue. The deterministic check is `test_injected_text_stays_data_and_tools_are_the_catalogue` (exact tool list, planted text only inside `<passage>`) |
| CC. Claude Code | CC1 pass | Two short calls on the signed-in subscription, as the plan allows |
| L. Layout | L390, L1280 pass | No sideways scroll; the panel fits |
| Z. Page errors | Z1 pass | 0 |

## Found and fixed during the runs

1. **The Threads tab crashed ("Something went wrong!") when a thread opened** (Playwright).
   - Cause: an expression-bodied effect, `useEffect(() => end.current?.scrollIntoView(…))`. Current Chrome's
     `scrollIntoView` returns a Promise, so React received a Promise as the cleanup and threw
     `destroy is not a function`.
   - Fix: block body. The rule is recorded in the design system.
2. **A stopped answer vanished at once** (K1). The thread dropped its local copy of the run as soon as it
   ended, taking the question and the "Stopped" notice with it. Only a `done` answer is saved, so now only
   a `done` run is dropped; a stopped or failed one stays until the next question.
3. **A Stop was recorded as `error`** (K3), with "RunCancelled" as the message. The factory now records
   `cancelled`, and `agent_runs.id` is the QA run id, so a row can be traced to its answer. Covered in
   `test_stop_cancels_a_run`.
4. Script-only fixes:
   - the header Threads button and the thread list share an accessible name, so the selectors are scoped
     to `ul`;
   - area crops open from a mouse press at their position, as in M1;
   - the reader reopens on the last page read, so the script goes to page 1 before selecting text there.
5. The M1 scenario script expected Explain and "Ask how it relates" to say "M2". It now accepts them
   disabled for lack of a provider, which is what M1's no-provider setup shows.

## Not covered here
- Ollama with a vision model (e.g. gemma). The vision-off path was run, and the image path was run with
  the dev model, but no real image answer.
- Codex (not installed).
