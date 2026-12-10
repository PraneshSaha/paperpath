# M6 scenarios: remote runners and open problems

Run by Claude in a **headed** browser (agent-browser) on a throwaway home, through
`scripts/scenarios/m6.sh <section>`. Real clicks, keys and selects drive the UI. Checks read the page,
the API, the database, the fake RunPod's call log and the files on disk. Results go to
`docs/testing/M6-results.md`.

**Setup** (`m6.sh up`)
- A fresh `PAPERPATH_HOME`, dev mode, port 7916, `PAPERPATH_SCHOLAR=synthetic`, and 60 seeded past
  days.
- A file-backed test keyring (`tests/backend/fixtures/file_keyring.py`). Fake keys only; the real
  Keychain is never touched.
- **SSH host**: a user-space sshd on 127.0.0.1 (`tests/backend/fixtures/sshd.py`), with its own host
  key and a throwaway client key. It is reached through an ssh config passed by
  `PAPERPATH_SSH_CONFIG`, which defines:
  - `pp-test`, whose host key is known;
  - `pp-unknown`, the same server with an empty known-hosts file.

  No system setting or `~/.ssh` file is touched. The host's remote folder is under the scratch
  directory.
- **RunPod**: `paperpath dev fake-runpod` on port 7990. It is a stand-in for the v2 REST API: GPU
  catalog, create, get, list, delete, `stopAt`, terminate-on-exit. Its pods are folders on the test
  sshd, and each pod's main process is the real dead-man script. The app reaches it through the dev-only
  `PAPERPATH_RUNPOD_API`. The key is `rp_fake_test_key`. Nothing contacts RunPod, and nothing is spent.
- **Fake planner**: the dev provider writes the exercises and mines four sourced open problems. It also
  plays a scripted Socratic opponent (one question per turn) and a rubric grader (`llm/dev_fakes.py`).
- **Live (section O)**: **Claude Code** (`haiku`) is routed to the `socratic` role only; the grader stays
  on the Fake planner. One short session: an answer, a reply, then I'm done. That makes two calls.
- Live RunPod is not run. It needs your API key and spends money.

Run order: `up S H R P N Q X L Z`, then `O`, then `down`.

| ID | Checks |
|---|---|
| S1 | Setup: an active path, level 1 ready on the local runner, open problems mined in the background after finalise (hidden) |
| H1 | Compute lists Local (default), SSH hosts and RunPod; no M6 placeholders left |
| H2 | Test on a host whose key isn't known says so in a sentence, with the `ssh` command to run; nothing is accepted for you |
| H3 | The unknown host is removed (inline confirm); Test on gpu-box reports reachable with OS, Python, uv and free disk |
| R1 | Choosing gpu-box for an exercise first lists exactly what each run uploads there, and what never does |
| R2 | The skeleton runs on the host: 0 / 6, and the run bar says "on pp-test" |
| R3 | The answer passes on the host: 6 / 6, level passed, +4 |
| R4 | Stop ends a sleeping run on the host within 15 s, and no process is left |
| R5 | The app restarts while a run is going on the host; it reattaches, the run finishes and its result comes back |
| P1 | The RunPod key is saved write-only (masked hint, empty field); Prices loads the GPU list with per-hour prices |
| P2 | Run tests on RunPod opens the confirmation before anything is rented: price, longest run (with setup), the most it can cost, the month's spend; no run exists yet |
| P3 | Confirmed: the run bar shows RunPod, the GPU, the cost so far and the stop-by time |
| P4 | The run passes on the pod (6 / 6), records its cost, and the pod is terminated |
| P5 | The create call RunPod saw: name `paperpath-run-…`, `stopAt`, restart policy NEVER with terminate-on-exit, no volume; the pod ends TERMINATED |
| P6 | With the monthly cap lowered, the confirmation refuses: which limit, how to change it, Start disabled |
| P7 | Dead-man switch: a pod past its deadline and a pod nobody checks on both end themselves |
| P8 | Check for leftover pods terminates an orphaned `paperpath-run-…` pod and names it |
| P9 | A pod PaperPath didn't create (`my-notebook`) is left running |
| N1 | Runs lists local, SSH and RunPod runs with result, runner, time and cost, and the month's RunPod spend |
| N2 | Stop on the runs page ends a live run, which then reads "stopped" |
| Q1 | The path ends with an "Open problems" stage card showing how many spine papers are left |
| Q2 | The stage is locked until the spine is done (count and next paper), and nothing about the problems shows |
| Q3 | Unlocked: one question to answer from what you read; Start stays off until a few sentences are written |
| Q4 | The opponent's first turn streams in: one pointed challenge; the sourced list stays hidden |
| Q5 | Three turns each way, in order, with "Turn 3 of at most 8" |
| Q6 | I'm done → an assessment on five 1–5 scales with a reason each, a verdict, a total and +15 points |
| Q7 | The reveal: each sourced problem with why it is hard and the papers that name it; the ones you didn't raise are marked |
| Q8 | Today's legend has an Open problems row with 15 |
| X1 | "Build a path for this problem" starts a child path with the problem as its topic, linked back to the parent |
| X2 | The child path builds through the usual builder into a draft |
| X3 | The parent lists its extension; Extend… offers fresh papers, a deeper stage, a weak concept and an open problem |
| X4 | "Go deeper on stage 1" builds another child path |
| L390-*, L1280-* | Open problems, Runs and Compute at 390 and 1280 px: no horizontal page overflow |
| Z1 | No page errors during the run |
| Z2 | The fake RunPod key is in the keyring only: not in the database dump or the server log |
| O1 | Live: Claude Code (haiku) challenges the answer with a question grounded in the path's papers |
| O2 | Live: the second turn follows up on the reply instead of repeating itself |
| O3 | The assessment comes back after the live debate; the second session doesn't pay again |
