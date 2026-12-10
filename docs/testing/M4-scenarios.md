# M4 scenarios: Quizzes, review and streak

Run by Claude in a **headed** browser (agent-browser) on a throwaway home, through
`scripts/scenarios/m4.sh <section>`. Real clicks, keys, drags and selects drive the UI; checks read the
page, the API and the database. Results go to `docs/testing/M4-results.md`.

**Setup**
- A fresh `PAPERPATH_HOME`, dev mode, test keyring, port 7913, `PAPERPATH_SCHOLAR=synthetic` (the
  stubbed scholarly world from M3). The embedding model is copied from an earlier run's cache, so nothing
  is downloaded.
- **Past days**: before the server starts, `paperpath dev seed-habit --days 60` writes 60 plausible days
  through the real rollover code (streak 53, goal 55), so Today has a history to show.
- **Fake planner**: the dev `test` provider. Quiz writing, grading and review grading are scripted
  (`llm/dev_fakes.py`: questions from page sentences, grading by term overlap, "no idea" scores 0), so
  checks are deterministic.
- **Section S** builds the path through the API (the same calls the UI makes): a synthetic topic path,
  finalised, with `gridpool.pdf` attached to the open paper through "Upload PDF".
- **Live (section O)**: **Claude Code** (`haiku`) is added and routed to the `quiz` and `grader` roles only;
  Fake planner stays the default. One quiz written and graded: two model calls on the subscription.
- No API keys are entered.

Sections run in order: `S Q R M T H L W Z`, then `O`. Each check is `ID — what — how it's judged`.

## S. Setup
| id | check |
|---|---|
| S1 | Active path; the first paper has a parsed PDF; the rest are locked |

## Q. Quiz
| id | check |
|---|---|
| Q1 | The reader, opened from a path (`?node=`), shows the stepper Read → Quiz → Implement (M5), a back link to the path and a Quiz button |
| Q2 | After three reading heartbeats (3 of 3 pages ≥ 70%) the quiz is written in the background; the reader button turns into "Take the quiz" without a reload |
| Q3 | The quiz page: 3 multiple-choice + 3 short answers, each with concept and page; `GET /quiz/node/…` carries no key, model answer or rubric before submit |
| Q4 | Answers are saved as you go: a reload keeps the picked options and the short answers |
| Q5 | Submit: a score pill, feedback on all 6 questions with a page link each, model answers on the 3 short ones |
| Q6 | Below 70% with no pass required: the paper is "needs review" and the next spine paper unlocks; the result card says so |
| Q7 | Every miss (< 60%) became a review card; `cards_added`, `/review/count` and the nav badge agree |
| Q8 | A feedback page link opens the reader at that page (page box shows it) |
| Q9 | The path's "Require a pass (70%)" checkbox is saved on the path |
| Q10 | Retake writes a fresh set: none of the 6 prompts repeat; the header says the path requires a pass |
| Q11 | An empty retake scores 0, but a later fail never undoes a completed paper: still "needs review", attempt 2 |
| Q12 | The next paper's first attempt with a pass required (PDF attached, "Write the quiz now", submitted empty): marked "retake", the paper after it stays locked, the result card says why |

## R. Review
| id | check |
|---|---|
| R1 | `/review` heading count = nav badge = API |
| R2 | Check answer: the back is shown, the agent grade and a suggested rating; four buttons with their FSRS intervals (1 min / 6 min / 10 min / 8 d for a new card), the suggestion outlined |
| R3 | Rate Good: the next card comes up, one fewer due, "1 reviewed · +0.5 pts" |
| R4 | An empty answer suggests Again without a grading call |
| R5 | In the reader, a drag-selected sentence tagged **Confusing** becomes a card with the quote on the front |
| R6 | Selection menu → **Add to review**: highlighted and carded (2 cards more in all) |
| R7 | Working through the queue ends on "All done for today" with when the next card is due |
| R8 | Review points so far are under the daily cap of 15 |

## M. Mastery
| id | check |
|---|---|
| M1 | The concept map shows the mastery legend; concepts are coloured weak / learning / mastered after the quiz and reviews |
| M2 | The concept drawer's mastery bar shows the same percent and level as the API |

## T. Today
| id | check |
|---|---|
| T1 | Streak card: the seeded streak (53), longest, freezes banked |
| T2 | Points ring "of 55 pts"; legend rows Reading, Reviews, Quiz (≥ 5 points), Notes written, Path finalised |
| T3 | "Why is today's goal N?" opens to the rule in numbers (median, × 1.05, cap, floor, plateau / ease-off) |
| T4 | Heatmap: one cell per day the API returns, 60 coloured days |
| T5 | Current path card: Now reading, Up next, Concepts mastered, Continue / Open path |
| T6 | Due card: review count from the API; papers needing a retake listed |
| T7 | The quick build box opens New path with the topic filled in |
| T8 | The sidebar "Now reading" link opens the current path paper in the reader, with the stepper and a back link to the path |

## H. Preferences → Habit
| id | check |
|---|---|
| H1 | A ceiling below the floor shows an error and Save stays disabled |
| H2 | Floor, ceiling and day start are saved |
| H3 | Reminder switched on at 20:30 is saved; the page says how it is shown and gives `paperpath remind install --at 20:30` |

## L. Reminder outside the browser
| id | check |
|---|---|
| L1 | `paperpath remind check` prints the points left today and the streak |
| L2 | `paperpath remind install --at 21:15 --dry-run` prints a launchd job (`dev.paperpath.remind`, hour 21) and writes nothing |

## W. Layout
| id | check |
|---|---|
| W1–W4 | At 390 px: Today, Review, the quiz page and Habit have no sideways page scroll and nothing past the edge (scroll strips excepted) |
| W5 | At 1280 px: streak, points and heatmap in one row; path and due cards in the next |

## Z. Page errors
| id | check |
|---|---|
| Z1 | No page errors during the run |

## O. Live (Claude Code, haiku, routed to `quiz` and `grader`)
| id | check |
|---|---|
| O1 | A retake is written by Claude Code from the paper's pages; every multiple-choice question has 4 options; the default provider is unchanged |
| O2 | Submitted answers are graded by Claude Code with written feedback on each short answer |
