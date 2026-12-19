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

# M9a-3 scenario results (Modal, on FakeModal)

`scripts/scenarios/m9a.sh` sections S Q X J R D N **M** A, headed browser, the server started with
`PAPERPATH_MODAL_FAKE` (runners/fake_modal.py), 2026-12-18. **48 PASS**, no page errors. The M6 RunPod
section (up S H R P: 18 PASS; P now uses the shared paid-run drawer and checks the install id in pod names),
M8 (32 PASS) and M7 (30 PASS) were re-run.

Backend: 624 tests pass. `tests/backend/integration/test_modal_runs.py`: write-only token and Save and
test; estimate; no confirmation → 409; a lower confirmed total → "estimate changed", nothing built or
created; a level-1 run end to end (image → Volume → tagged sandbox whose timeout is what the drawer showed →
6/6 → sandbox ended → Volume folder dropped → cost ≤ the confirmed total); monthly cap and per-run limit
refusals; the sweep (ours ended, another install's listed and untouched); an experiment's outputs and its
journal entry; stop (SIGTERM → cancelled < 30 s, sandbox ended); PaperPath closed mid-run → reattach →
succeeded; closed past Modal's timeout → timed_out, charged at most to the deadline; outputs over the cap
stay on the Volume. `tests/backend/unit/test_modal_client.py`: every SDK method and keyword exists in the
installed modal 1.7.1; every entry point gets the adapter's client; rates dated and ≤ 120 days old; SDK
errors read as sentences; install id and pod ownership. Frontend: 101 tests.

Mutation checks (each fails a test): no paid gate for experiments; accepting a confirmation below the
estimate; the sweep ending any PaperPath's sandboxes (not just this install's); cost not capped at the
deadline (caught by test_runner_base's run_cost test; the integration test reopens before the deadline).

Found and fixed on the way:
- The level run endpoint only accepted RunPod's confirmation shape: one `PaidConfirm` model now serves both
  providers and both endpoints.
- Costs under a cent read "$0.00" (a Modal run of seconds); they now read "<$0.01".
- M7's W5 still looked for an Export Markdown *link*, though M9a-2 made it the shared download button; its
  earlier pass ran against an older build. It now clicks the button and waits for "Saved ….notes.md".

**Not yet done: the live gate.** `uv run python scripts/modal_smoke.py` (the user runs it with their own
token; Claude never does). Its logic was checked offline with `--fake <folder>` (16/16).

| ID | Result | Check | Detail |
|---|---|---|---|
| M1 | PASS | Compute shows Spending this month (RunPod and Modal against their caps) and a Modal card, not set up | RunPod $0.00 $20.00 / Modal $0.00 $20.00 |
| M2 | PASS | Save and test: connected to the workspace; both token fields are cleared and the secret appears nowhere | Modal connected · fake-workspace Sandboxes billed per second, for exercises (levels 1–2) a |
| M3 | PASS | the default GPU list shows each GPU with its hourly rate, and the rates' date | CPU only · $0.47/hr / T4 · $1.01/hr / L4 · $1.22/hr |
| M4 | PASS | choosing Modal turns Run into Run… (see cost); nothing has run yet | Run… (see cost) · modal runs: 0 |
| M5 | PASS | the drawer shows the rate per second and hour, the longest run, the most it can cost, the limit, the month, what closing does, and the rates date | GPU CPU only · $0.47/h T4 · $1.01/h L4 · $1.22/h A10 · $1.46/h L40S · $2.47/h A100 40 GB · $2.66/h A100 80 GB · $3.16/h H100 · $4.77/h Rate $0.00041/s · $1.46 p |
| M6 | PASS | Start: the console streams from the sandbox and the run succeeds; its journal entry says Modal with a cost | 21:29 run succeeded Modal · 2.5 s · <$0.01 Building the image on Modal (Python 3.12; pytest==9.2.0). The first build of a package list takes |
| M7 | PASS | the outputs came back into the experiment folder; the run's folder on the Volume was dropped | runs/run-<id>/outputs · volume folder gone |
| M8 | PASS | Runs: the Modal row shows its GPU and cost; Modal this month shows in the header | 18/12/2026, 21:29 experiment Modal smoke on the fake Command Modal · A10 finished 2.5 s <$0.01 · Runs RunPod this month: $0.00 Modal this month: <$0.01 Exercise |
| M9 | PASS | a run that could take Modal over its monthly cap is refused in the drawer: Start disabled, the reason given | Can't start this run This run could cost up to $0.78, and $0.00 of this month's $0.50 cap is spent. Raise the monthly cap in Preferences → Compute, or lower thi |
| M10 | PASS | Check for leftover sandboxes: none left behind by the run | No leftover PaperPath sandboxes on Modal |
| M11 | PASS | the spending table now shows the Modal run's cost against its cap | Modal <$0.01 $10.00 · spent 0.0014 |
| A1280_preferences_compute | PASS | no horizontal scroll at 1280px on /preferences/compute, and nothing spills out of a card | 1280/1280 |
| A390_preferences_compute | PASS | no horizontal scroll at 390px on /preferences/compute, and nothing spills out of a card | 390/390 |


## M9a-4: choose the machine (GPU and CPU) per experiment (2026-12-19)
Plan §9.10, Fable review (13 findings, all taken), approved mock. Commits: the monthly-cap fix (Fable 1) on its
own, then this.

- Backend: all tests pass (new: tests/backend/unit/test_machines.py; Modal machine, save-on-Start,
  budget-shortened and cap tests in test_modal_runs.py; RunPod experiments as CPU and GPU pods with the
  pod-price check in test_remote_runs.py). Frontend: 103 tests.
- Headed: m9a.sh S Q X J R D N M G A 59/59 (G is new; M3/M5 updated for the picker and "/hr"); m6.sh E 7/7
  (new: experiments on RunPod pods); m6.sh S H R P 19/19 (P1/P2 updated for the picker).
- Mutation checks (each fails a test): no cap reservation at insert; no pod-price check after create; Start not
  saving the confirmed machine.
- The live smoke scripts were dry-run against the fakes: modal_smoke.py gains check 8 (a sandbox reserving less
  than its limit uses memory above the reservation); the new runpod_smoke.py passed 7/7 on the fake RunPod
  (catalogue, CPU pod body and image, cost = per-vCPU price x vCPUs, SSH and python3, dead-man switch, nothing left).

Found and fixed on the way:
- m6.sh had no `setSel` helper, so choosing a runner from the select silently did nothing (E2 at first).

**Live gates (run by the user, 2026-12-19):** `scripts/runpod_smoke.py` 7/7. `scripts/modal_smoke.py` first
16/17: the exec carrying Stop's SIGTERM hung for the whole run, so Stop waited until the sandbox timed out.
Fixed in 38be970 (the exec is given up on after 15 s and the sandbox is ended through Modal's API); rerun 17/17.

| ID | Result | Check | Detail |
|---|---|---|---|
| G1 | PASS | Compute: Modal's default machine is the shared picker: every GPU up to B300 with its own rate, cores and memory, and the price split | 12 GPUs · GPU $0.99/hr + CPU and memory up to $0.47/hr = up to $1.46/hr You pay for what the run uses, from about $1.23/hr for a l |
| G2 | PASS | saving the default machine: CPU only, 1 core, 2 GiB is what Modal now starts from | {"gpu":"","cpu":1,"memory_gib":2} |
| G3 | PASS | Start experiment: Where it runs lists the runners; choosing Modal shows the picker preset from the Compute defaults | Where it runs Local Modal pay per second Starts from your defaults in Compute. Each provider keeps its own machine, so switching back restores it. You |
| G4 | PASS | picking T4 re-prices the machine from the server: the GPU part appears in the split | GPU $0.54/hr + CPU and memory up to $0.19/hr = up to $0.73/hr You pay for what the run uses, from about $0.71/ |
| G5 | PASS | Create: the experiment runs on Modal with the chosen machine saved; the Run card says it, without the defaults pill | T4 · 1 core · 2 GiB Change · {"modal":{"gpu":"T4","cpu":1,"memory_gib":2}} |
| G6 | PASS | Change opens the same picker; Save stores 4 GiB for the next runs and the line updates | T4 · 1 core · 4 GiB Change |
| G7 | PASS | Run… (see cost): the confirmation shows the experiment machine, the split, at most, and that Start saves a change | GPU CPU only T4 · 16 GB · $0.54/hr L4 · 24 GB · $0.74/hr A10 · 24 GB · $0.99/hr L40S · 48 GB · $1.99/hr A100 40 GB · 40 GB · $2.19/hr A100 80 GB · 80  |
| G8 | PASS | a change in the confirmation, then Cancel: the experiment keeps its machine (estimates never save) | {"gpu":"T4","cpu":1,"memory_gib":4} |
| G9 | PASS | a per-run limit that buys less than the time limit says when the run stops, and Start stays allowed | stops after 2 min: your per-run limit of $0.05 (the time limit is 30 min) |
| G10 | PASS | Start saves the confirmed machine (2 cores) and the run keeps it; Change waits while the run is going | {"gpu":"T4","cpu":2,"memory_gib":4} · T4 · 2 cores · 4 GiB Change |
| G11 | PASS | the run succeeds on that machine and the Runs page names it | T4 · 2 cores · 4 GiB |
| E1 | PASS | RunPod is offered for experiments now | Local / RunPod |
| E2 | PASS | Change → CPU pod: CPU types from the live catalogue, vCPUs, memory following the type, a per-pod price | Compute-Optimized · 2 GB per vCPU · $0.03/vCPU/hr / General Purpose · 4 GB per vCPU · $0.046/vCPU/hr · l models, CPU-bound code. CPU pod $0.06/hr Bill |
| E3 | PASS | the confirmation shows the CPU pod and its price, and nothing is rented yet | GPU pod CPU pod CPU type Compute-Optimized · 2 GB per vCPU · $0.03/vCPU/hr General Purpose · 4 GB per vCPU · $0.046/vCPU/hr vCPUs 2 4 8 16 32 Memory 4 |
| E4 | PASS | the CPU-pod run succeeds | Runs RunPod · 19/12/2026, 12:17 succeeded 0.5 s <$0.01 |
| E4b | PASS | RunPod saw a CPU pod (cpu body, the CPU image, no gpu, disk within the cap), now terminated | {'id': 'cpu3c', 'vcpuCount': 2} runpod/base:3.0.0-ubuntu2404 20 |
| E5 | PASS | switching to a GPU pod in the confirmation lists the GPUs by cloud with prices; the total follows | Rate $0.17/hr · RTX A4000 Longest run 30 min, plus about 15 min to start the pod and install packages At most $0.13 — th |
| E6 | PASS | the GPU-pod run succeeds; Start saved the GPU machine for the experiment | {"kind":"gpu","gpu_id":"NVIDIA RTX A4000","count":1,"cloud":"SECURE"} |
