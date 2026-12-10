# M4 results: Quizzes, review and streak

Run on 2026-12-10 by Claude in a **headed** browser (agent-browser, 1280×900, plus 390 px for the
layout checks). The final run started from an empty, throwaway `PAPERPATH_HOME` on port 7913, seeded
with 60 past days, with the synthetic scholarly world, using `scripts/scenarios/m4.sh` in the order
`S Q R M T H L W Z O` (rerun after the quiz prompt change below). Screenshots and the raw results file are in
`docs/testing/evidence/m4/`.

## Summary

| | Result |
|---|---|
| Scenario checks (final clean run + live) | **44 pass, 0 fail** (42 on the Fake planner, 2 live) |
| pytest | 315 passed with `-m ""` (incl. perf): 19 new unit tests (goal rules, rollover, caps, freezes, heatmap, FSRS, suggestion, mastery), 6 new API integration tests (quiz → unlock → retake, require-pass, review from highlights, Today, Habit settings), an SSE event-name guard, a Retry-After cap test |
| `make perf` | 58 passed |
| vitest | 51 passed (5 new: ring arc, heatmap columns, sparkline path, reminder timing) |
| Playwright | 8 passed (new `zz-learn`: attach a PDF → quiz → unlock rule → review badge and a rating → Today legend and why-goal) |
| ruff (check and format), mypy, tsc | clean |
| Bundles (gzip) | Shell JS ~165 KB (M3 ~158: Today moved from a placeholder into the shell). Quiz (3 KB) and Review (2 KB) are lazy chunks |

## Models in the run

`agent_runs` at the end of the run:

| Agent | Provider · model | Status | Runs | Tokens in / out | Avg duration |
|---|---|---|---|---|---|
| path_intent, path_concepts, path_pedagogy | Fake planner · planner | ok | 1 each | — | <1 s |
| quiz_gen | Fake planner · planner | ok | 3 | — | <1 s |
| quiz_grade | Fake planner · planner | ok | 1 | — | <1 s |
| review_grade | Fake planner · planner | ok | 1 | — | <1 s |
| quiz_gen | Claude Code (routed, not default) · haiku | ok | 1 | 3199 / 3527 | 19.8 s |
| quiz_grade | Claude Code · haiku | ok | 1 | 2912 / 1312 | 8.5 s |

The live part made two calls on the subscription.

## What the run showed
- **Quiz written while you read (Q2).** Three heartbeats on a 3-page paper crossed 70% and queued
  `quiz_gen`; the reader's button changed to "Take the quiz" from the `quiz.changed` event.
- **First attempt (Q5–Q7)**: 39%, "needs review", Fast R-CNN unlocked, +8.9 focus points (5 + 10 × 0.39),
  4 misses → 4 review cards, badge 4.
- **Retakes (Q10–Q12)**: a retake repeated none of the 6 prompts. A 0% retake left paper 1 at "needs
  review" (completion is never taken back). With "require a pass" on, paper 2's first attempt at 0%
  became "retake" and Faster R-CNN stayed locked, with the reason on the result card.
- **Review (R2)**: "Agent grade: 33%. Some of it is missing… Suggested rating: Hard", buttons Again 1 min /
  Hard 6 min / Good 10 min / Easy 8 d. A Confusing highlight and Add to review each made one card.
- **Mastery (M2)**: "mastered · 75% from 5 answers (quizzes and reviews)", same as the API.
- **Today (T3)**: "The median of your last 14 active days is 61.6 points. 61.6 × 1.05 = 64.7, rounded to
  65. The cap is the lower of last goal × 1.15 (63.2) and your ceiling (60)… it holds at 55 instead of
  growing." Streak 53, 2 freezes banked, freeze days outlined in the heatmap.
- **Live (O1–O2)**: Claude Code wrote 5 conceptual questions (4 options on each MCQ) and graded the
  short answers with specific feedback. The questions, after the prompt change:
  1. Why is pooling every region into a fixed-size grid needed for the classifier and box heads to work
     across regions of different scales? (MCQ)
  2. The trade-off of one shared feature map: what is gained, and what happens to speed if each region
     ran its own network? (short)
  3. Why does pooling from one shared map help when there are very many candidate boxes? (MCQ)
  4. What would you check before trusting the claimed speed advantage, and when might it shrink? (short)
  5. Why do two heads share one pooled input, and what changes if they needed different resolutions?
     (short)

## Bugs found by the run and fixed
| Found | Fix |
|---|---|
| None of the M4 server events reached the browser: `quiz.changed`, `review.changed` and `habit.changed` weren't in the EventSource's listened names (named SSE events are dropped otherwise). Pages updated only after their own mutations | Added to `EVENT_TYPES`; a pytest now fails if the backend publishes a name the frontend doesn't listen for |
| "Write the quiz now" could stick on "Writing your quiz…": the job finished before the POST response, and the stale "generating" response overwrote the fresh state | The quiz page refetches after a "generating" response; the quiz query polls every 4 s while generating, as a fallback for a missed event |
| Add to review on a Confusing highlight made a second card for the same highlight | One card per highlight: `POST /review/cards` returns the existing one (`created: false`) |
| A 429 with "Retry-After: 69743" (OpenAlex's keyless daily budget) put the identify job to sleep for 19 hours, blocking the job queue | A Retry-After over 120 s fails the request at once with the usual plain sentence |
| On the "No PDF yet" reader page, the back link said Library for a path paper | It says Path and goes to the path, as on the normal reader |
| Today's legend wrapped ("Reading · 0 / min") and the ring showed 2 for 2.2 points | Nowrap legend rows, wider middle column, one decimal in the ring |
| The perf data generator wrote review cards with the same source, which the new unique index rejects | Unique source ids |

## Quiz questions test concepts, not recall (after the first run)
The first live quiz opened with "what does reference [4] contribute?". At the user's direction the quiz
writer now asks holistic, conceptual questions:
- the prompt asks for why / what-if / trade-off / comparison / failure-case questions that need the
  paper's argument, standing on their own (no "on page N", no copied quotes), with misconceptions as
  MCQ distractors; it forbids reference-list, citation-number, author, figure/table/equation-number
  and exact-number questions;
- the reference list (and anything after it) is cut from the text before the model sees it, which
  also cut the live call's input from ~11.9k to ~3.2k tokens;
- a server check drops recall-style questions a model writes anyway (`is_recall`), and the dev fake
  writes concept questions too.
Rerun: 44/44. One live question still mentions "the excerpt", but asks the learner to judge a claim,
not recall it.

## Known gaps
- The browser reminder needs a tab open and notification permission; the headed run can't grant
  permission, so L checks the CLI path and vitest checks the timing rule (`reminderDue`).
