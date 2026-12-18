# M7 scenario results

`scripts/scenarios/m7.sh` (sections S P R W Q A), headed browser, synthetic scholar and the fake model, 2026-12-18.
30 PASS checks.

| ID | Result | Check | Detail |
|---|---|---|---|
| S1 | PASS | setup: an active topic path with landmarks, the first landmark's PDF in the library | path <path>, 4 landmarks |
| P1 | PASS | landmarks show Suggested with Mark primary and Dismiss; Accept all counts them; nothing is primary yet | 4 suggested · Accept all suggestions (4) |
| P2 | PASS | Mark primary makes one paper primary (dots appear, toast says five passes); Dismiss hides another suggestion | 1 primary · 2 still suggested |
| P3 | PASS | the dismissal is stored as the learner's choice (state none in the list, dismissed in the detail card) | primary,dismissed,suggested,suggested,none,none,none,none |
| P4 | PASS | Accept all marks every remaining suggestion primary and the button goes away | 3 primary ·  |
| P5 | PASS | the Dimensions view compares primary papers by this path's dimensions (proposed once a paper was chosen) | 5 dimensions × 3 papers |
| R1 | PASS | Passes tab: five passes, primary callout, no Concepts or Path context tab, the header shows Primary | Notes/Outline/Threads/Passes |
| R2 | PASS | an answer saves itself after a pause; pass 1 shows started, and it's stored with the paper | started,open,open,open,open |
| R3 | PASS | selecting text in an answer offers → Question and → Experiment idea | → Question → Experiment idea |
| R4 | PASS | it lands in the bank as a question, with the quote, Pass 1 as source, the paper linked | Pass 1 · 1 paper |
| R5 | PASS | Mark done turns pass 1 done (✓) and its button becomes Reopen | Reopen |
| R6 | PASS | Discuss this pass opens a review thread titled Pass 1 review, inside the Passes tab | Pass 1 review: Understand the claim |
| R7 | PASS | Export offers the annotated PDF and Notes & passes (Markdown); the Markdown has the answer | Annotated PDF / Notes & passes (Markdown) |
| W1 | PASS | the wide view shows the paper, its five dots, pass 2's dimensions with answer boxes, and the critique | 5 dimensions |
| W2 | PASS | Add puts the learner's own dimension on the path, marked yours | 6 dimensions |
| W3 | PASS | Propose more adds suggestions beside the dimensions and never replaces the learner's own | 2 suggestions |
| W4 | PASS | Keep makes a suggestion a dimension; Remove takes the learner's off the path and keeps the answer | 6 dimensions · answer kept |
| W5 | PASS | the critique saves, and Export Markdown links the notes file | done,started,open,open,started |
| W6 | PASS | the path's comparison now shows the learner's answers in their cells | 4 filled cells (titles included) |
| Q1 | PASS | Questions is in the nav; the pass question is there with its quote and source, and the M8/M9a buttons wait | question Rich feature hierarchies for accurate object detection and semantic segmentation · Pass 1 · R-CNN and fast object detection open ex |
| Q2 | PASS | New question adds an experiment idea; the counts follow | All 2 Open 2 Exploring 0 Answered 0 Dropped 0 |
| Q3 | PASS | changing a status moves the item; the Exploring filter shows just it | All 2 Open 1 Exploring 1 Answered 0 Dropped 0 |
| Q4 | PASS | the kind filter shows only experiment ideas | 1 shown |
| A-1280-pathspathdaafdf | PASS | no horizontal page scroll at 1280px on /paths/<path> | 1280 ≤ 1280 |
| A-1280-readpassespathpathdaafdf | PASS | no horizontal page scroll at 1280px on /read/1/passes?path=<path> | 1280 ≤ 1280 |
| A-1280-questions | PASS | no horizontal page scroll at 1280px on /questions | 1280 ≤ 1280 |
| A-390-pathspathdaafdf | PASS | no horizontal page scroll at 390px on /paths/<path> | 390 ≤ 390 |
| A-390-readpassespathpathdaafdf | PASS | no horizontal page scroll at 390px on /read/1/passes?path=<path> | 390 ≤ 390 |
| A-390-questions | PASS | no horizontal page scroll at 390px on /questions | 390 ≤ 390 |
| A-ctl | PASS | the primary control's buttons share a height with the other small buttons | control 28px, toolbar 34px |
