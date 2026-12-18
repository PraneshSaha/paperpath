# M9a-2 scenario results

`scripts/scenarios/m9a.sh` (sections S Q X J R D N A), headed browser, synthetic scholar, the fake model, one imported test PDF; the experiment runs on this Mac with uv. 2026-12-18.
35 PASS, no page errors. The M8 (32 PASS) and M7 (30 PASS) scenarios were re-run after M9a-2; their Questions checks now expect Start experiment to be enabled.

Backend: 616 tests pass (`tests/backend/integration/test_journal_api.py`: idea → experiment, files, dropped requirement lines, notes and filters, removal; a local run with snapshot, outputs, live entry facts, Clean up and export; an SSH run on the throwaway sshd bringing outputs back). Frontend: 99 tests (journal day grouping and durations; the token-carrying download).

Mutation checks (each fails a test): no run entry when a run ends; the snapshot copying `runs/` and `outputs/`; removing an experiment during a live run; deleting a run's entry; a removed experiment's entries still listed.

Found and fixed on the way:
- **M7's Markdown export was broken** (pre-existing): the passes page link and the Reader's "Notes & passes (Markdown)" opened `/api/papers/<id>/notes.md` without the token, so the server answered 403. Downloads now go through one shared `download()` in `lib/api.ts` (token header, server's file name, blob save); the experiment export uses it too. Check N1.
- The run entry's log box inherited the console's 200px minimum height; the long folder path spilled out of the Files card. The alignment checks now also fail when anything spills out of a card.
- The local runner is labelled by the shared `runnerLabel` ("Local") everywhere, not "This Mac" in some places.

| ID | Result | Check | Detail |
|---|---|---|---|
| S1 | PASS | setup: an active path, an experiment idea linked to one of its papers, a question | A=path-<id> paper=1 |
| Q1 | PASS | every idea and question offers Start experiment (enabled) | 2 buttons |
| Q2 | PASS | the drawer is filled from the idea: a short title, the text as hypothesis, its paper ticked; the idea will move to exploring | Swap RoI pooling for RoIAlign and compare box accuracy |
| Q3 | PASS | Create opens the experiment page; the toast says the idea is exploring | /journal/exp-<id> · Experiment created · the idea is now exploring |
| Q4 | PASS | Questions: the idea is exploring and shows Experiment: <title>; the question still offers Start experiment | Experiment: Swap RoI pooling for RoIAlign and compare box accuracy |
| X1 | PASS | files list main.py and requirements.txt; main.py is open in the editor; the folder path is shown | main.py, requirements.txt |
| X2 | PASS | typing in the editor saves main.py into the experiment's folder | <home>/experiments/exp-<id>/main.py |
| X3 | PASS | a --extra-index-url line is reported as not used, not silently dropped | Not used: --extra-index-url https://download.pytorch.org/whl/cu124. Only plain package lines are ins |
| X4 | PASS | Run waits for the environment: the review lists numpy and pytest, with Install | numpy no exact version / pytest==9.2.0 |
| X5 | PASS | Install builds the environment, then Run appears | ready |
| X6 | PASS | Run streams the console live and shows Stop while it runs | binned256 success 0.410 continuous success 0.590 |
| X7 | PASS | when it ends, the run is listed as succeeded and the journal gets its entry with the log tail | 20:38 run succeeded Local · 2.1 s binned256 success 0.410 continuous success 0.590 + Add what this shows |
| X8 | PASS | the run's outputs and the code that produced them are kept in the folder under runs/<run>/ | runs/run-<id>/{outputs,code} |
| X9 | PASS | you can write what the run shows under it, and add a note to the experiment | 2 entries |
| X10 | PASS | status → done; the Markdown export has the hypothesis, the run with its log, and the notes | done · 24 lines |
| X11 | PASS | Export Markdown in the page saves the file under the experiment's name | Saved swap-roi-pooling-for-roialign-and-compare-box-accuracy.md |
| J1 | PASS | Journal is in the nav after Questions and opens the timeline, grouped by day | New path,Today,Paths,Library,Questions,Journal,Review,Runs,Preferences,Rich feature hierarchies for accurate object detection… start reading |
| J2 | PASS | Runs shows only run entries | run |
| J3 | PASS | a free note, about a paper, lands at the top of Today | 20:38 note GridPool: Shared-Feature Region Pooling for Fast Object Detection Every bottleneck question here is about whe |
| J4 | PASS | the experiments list shows it with its status and its last entry | Swap RoI pooling for RoIAlign and compare box accuracy done 1 paper · last entry today |
| J5 | PASS | filtering by experiment hides the free note | 2 entries |
| J6 | PASS | New experiment opens a blank form (title, hypothesis, papers) | Start an experiment |
| R1 | PASS | Runs lists the experiment's run as a Command, linked to the experiment; RunPod spend shows | 18/12/2026, 20:38 experiment Swap RoI pooling for RoIAlign and compare box accuracy Command Local finished 2.1 s — |
| D1 | PASS | Remove → the Journal; the toast names where the folder went | Removed. Its folder was moved to <scratch> |
| D2 | PASS | the folder was moved aside with its files, not deleted | <home>/experiments/exp-<id>.trash-20261218T150908 |
| D3 | PASS | its entries and card are gone; the free note stays | 1 entries |
| N1 | PASS | Reader → Export → Notes & passes (Markdown) saves the file (no 403) | Saved gridpool-shared-feature-region-pooling-for-fast-object-detec.notes.md |
| A1280_journal | PASS | no horizontal scroll at 1280px on /journal, and nothing spills out of a card | 1280/1280 |
| A1280_journal_exp | PASS | no horizontal scroll at 1280px on /journal/exp-1e1ab39d9911, and nothing spills out of a card | 1280/1280 |
| A1280_questions | PASS | no horizontal scroll at 1280px on /questions, and nothing spills out of a card | 1280/1280 |
| A1280_runs | PASS | no horizontal scroll at 1280px on /runs, and nothing spills out of a card | 1280/1280 |
| A390_journal | PASS | no horizontal scroll at 390px on /journal, and nothing spills out of a card | 390/390 |
| A390_journal_exp | PASS | no horizontal scroll at 390px on /journal/exp-1e1ab39d9911, and nothing spills out of a card | 390/390 |
| A390_questions | PASS | no horizontal scroll at 390px on /questions, and nothing spills out of a card | 390/390 |
| A390_runs | PASS | no horizontal scroll at 390px on /runs, and nothing spills out of a card | 390/390 |
