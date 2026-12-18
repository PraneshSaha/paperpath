# M8 scenario results

`scripts/scenarios/m8.sh` (sections S Q E C T O A), headed browser, synthetic scholar and the fake model, 2026-12-18.
32 PASS checks, no page errors. The M7 scenarios were re-run after M8: 30 PASS.

Backend: 605 tests pass (`tests/backend/integration/test_onward_api.py`, the known-paper selection tests in `tests/backend/pathbuilder/test_select.py`, best-score recording in `test_quiz_review_api.py`). Mutation checks: removing the known-paper filter in selection, the carry-over at finalise, the keep-the-best rule, or Add back's un-marking each fails a test.

| ID | Result | Check | Detail |
|---|---|---|---|
| S1 | PASS | setup: two active paths; 3 papers read on the first (one quiz below 70%), one primary, two questions | A=<path> B=<path> |
| Q1 | PASS | each open question offers Extend path from this; Start experiment still waits for M9a | 2 extend buttons |
| Q2 | PASS | the drawer defaults to the question's path and lists the papers you've read, the linked one first; a failed quiz still counts | 4 read · Real-time detection transformers revisited 2026 linked to th |
| Q3 | PASS | choosing None keeps only the question's own papers as read | 1 read |
| Q4 | PASS | Build path opens the new path, building; the toast says the question is exploring | /paths/<path> · Building the path. The question is now exploring |
| Q5 | PASS | the draft shows where it came from and is built on the 4 read papers, none of which is on it | Extended from R-CNN and fast object detection toward your question: “Why do region proposals stay the bottlene |
| Q6 | PASS | Add back puts a read paper on the draft; it leaves the Built-on list | Built on 3 papers you've read |
| Q7 | PASS | the question is exploring and links to its path; the other still offers Extend | Path: Why do region proposals stay the bottleneck once the features are shared? |
| E1 | PASS | Extend… lists the two new entries under the M6 ones | Fresh papers on this topic last 12 months / Go deeper on a stage… / A concept you're weak on… / From an open problem after the debate / Toward one of your questions… your questions / Combine with othe |
| E2 | PASS | the picker lists this path's open question without a path yet (the extended one is gone) | experiment idea Swap selective search for a learned proposal head and time both. Choose |
| E3 | PASS | Choose opens the same build drawer for that idea | Build a path toward this question |
| E4 | PASS | Combine with other paths… opens New path on Combine with this path ticked | ?combine=<path> · 1 ticked |
| C1 | PASS | with two paths ticked: the unfinished primary paper is kept, the read papers are listed, a draft can't be ticked | 1 kept · 3 read · Build disabled until a goal |
| C2 | PASS | Build path starts the combined build; the log ends with Review draft path | draft ready |
| C3 | PASS | the combined draft: combined from both, built on the read papers, the kept paper on it and still primary | Combined from R-CNN and fast object detection · Region-based object detection |
| C4 | PASS | the parent links to the paths it was extended and combined into | Combined into Fast detectors end to end Extensions: Why do region proposals stay the bottleneck once the features are shared? |
| T1 | PASS | the added-back paper (quiz 80% on the first path) starts done, its row says where it was passed | 3 Rich feature hierarchies for accurate object detection and semantic segmentation 2014 ✓ Passed on R-CNN and fast object detection (80%) 1  |
| T2 | PASS | its detail card shows the note and offers Retest (a lower score keeps the best) | ✓ Passed on R-CNN and fast object detection (80%) |
| O1 | PASS | a revealed problem offers Add to Questions next to Build a path | Build a path for this problem Add to Questions |
| O2 | PASS | Add to Questions puts it in the bank once (the button becomes a link) | In Questions |
| A-1280-questions | PASS | no horizontal page scroll at 1280px on /questions | 1280 ≤ 1280 |
| A-1280-pathspathdce | PASS | no horizontal page scroll at 1280px on /paths/path-8d93c31396e8 | 1280 ≤ 1280 |
| A-1280-pathspathefecf | PASS | no horizontal page scroll at 1280px on /paths/path-8ef1825e97cf | 1280 ≤ 1280 |
| A-1280-pathsnewcombinepathaffad | PASS | no horizontal page scroll at 1280px on /paths/new | 1280 ≤ 1280 |
| A-1280-pathspathaffad | PASS | no horizontal page scroll at 1280px on /paths/path-1a660f0fa9d1 | 1280 ≤ 1280 |
| A-390-questions | PASS | no horizontal page scroll at 390px on /questions | 390 ≤ 390 |
| A-390-pathspathdce | PASS | no horizontal page scroll at 390px on /paths/path-8d93c31396e8 | 390 ≤ 390 |
| A-390-pathspathefecf | PASS | no horizontal page scroll at 390px on /paths/path-8ef1825e97cf | 390 ≤ 390 |
| A-390-pathsnewcombinepathaffad | PASS | no horizontal page scroll at 390px on /paths/new | 390 ≤ 390 |
| A-390-pathspathaffad | PASS | no horizontal page scroll at 390px on /paths/path-1a660f0fa9d1 | 390 ≤ 390 |
| A-390-drawer | PASS | the build drawer fits a phone (full width, nothing cut off) | 390px drawer |
| A-row | PASS | Extend path from this lines up with the other small buttons in the card's toolbar | 28px both |
