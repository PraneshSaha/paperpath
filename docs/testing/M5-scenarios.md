# M5 scenarios: Implementation exercises (local)

Run by Claude in a **headed** browser (agent-browser) on a throwaway home, through
`scripts/scenarios/m5.sh <section>`. Real clicks, keys and selects drive the UI. Code goes into Monaco
through its editor API, as a paste would. Checks read the page, the API, the database and the files on
disk. Results go to `docs/testing/M5-results.md`.

**Setup**
- A fresh `PAPERPATH_HOME`, dev mode, test keyring, port 7915, `PAPERPATH_SCHOLAR=synthetic`, and 60 seeded
  past days (as in M4).
- `PAPERPATH_TB_IDLE_S=20` shortens TensorBoard's idle shutdown from 10 minutes to 20 seconds, so B5
  can watch it happen.
- `uv` on PATH: exercise environments are real uv venvs under `$HOMEDIR/envs/<hash>`, installed with
  numpy, pytest and (level 3) tensorboard from PyPI. Torch is downloaded only in the live section, if
  the model asks for it.
- **Fake planner**: the dev provider writes a deterministic three-level numpy exercise
  (`llm/dev_fakes.py`):
  - L1: IoU and smooth L1.
  - L2: RoI max pooling. Its first draft has a wrong expected value in one test, so validation fails
    once and the retry runs every time.
  - L3: logistic regression trained on a synthetic two-blob set, logging to TensorBoard.
- **Live (section O)**: **Claude Code** (`haiku`) is routed to the `impl` role only; Fake planner stays
  the default. One level is written for the GridPool paper and one failure is explained, which makes two
  or more model calls on the subscription.
- No API keys are entered.

Run order: `S A E W T H D B C L Z`, then `O`.

| ID | Checks |
|---|---|
| S1 | Setup: active path, the first paper has a parsed PDF and is tagged fully implementable |
| A1 | Implement step: the stepper reads Read · Quiz · Implement; three level pills (L2/L3 off until L1 exists); "Write level 1" with its 4 points |
| A2 | The level is written and waits for its environment (`needs_env`, draft 1, no solution sent) |
| E1 | Env confirmation: pinned packages, all on the allowlist, a download-size line, the not-a-sandbox sentence, Install |
| E2 | Install shows uv's output while it runs |
| E3 | After install the level is validated (tests pass on the solution, fail on the skeleton) and the workspace opens |
| E4 | The env exists at `$HOMEDIR/envs/<hash>/bin/python` |
| W1 | File tabs: `ops.py` and the locked `tests/test_ops.py`; spec, checklist, the paper's passage |
| W2 | The tests tab shows the hidden tests and Monaco refuses edits there |
| W3 | Typing autosaves (800 ms) to the workspace file on disk |
| W4 | A reload keeps the edit |
| W5 | Reset file restores the skeleton, with a toast |
| W6 | `../x.py`, `/etc/passwd`, `tests/…`, `.env`, `run.sh` and four-level paths are refused (400) |
| T1 | Run tests on the skeleton: 6 failing rows, each with its docstring, the assertion text and Explain |
| T2 | The console keeps pytest's output |
| T3 | Explain this failure: an explanation in the Hints tab, without the fix |
| T4 | The reference answer passes 6 / 6: "passed · +4", the L1 pill turns green |
| T5 | Today's legend shows "Implementation · 1 level", 4 points |
| T6 | Stop ends a run that sleeps for a minute (process group killed); the result says Stopped |
| H1 | Level 2 reuses the env without asking; its first draft failed validation and the second is used |
| H2 | Three hints escalate (conceptual → the line → a partial snippet), then no more hints |
| H3 | Show solution asks first and says the level then counts as assisted (half points) |
| H4 | The solution opens read-only in its own tab; the level is marked assisted |
| H5 | Passing an assisted level earns 3 instead of 6 |
| D1 | Level 3 needs a different env (adds tensorboard), so it asks again |
| D2 | The synthetic set gets a default 400-sample subset; validation trains on it; the Dataset button shows it |
| D3 | The picker on MNIST: 600 samples = 1%, a 12 MB one-off download, the subset is an index |
| D4 | ImageNet is gated: its terms, Attach folder, disabled until a folder is given |
| D5 | Choosing a 300-sample subset indexes it and closes the drawer; the same choice again gives the same index |
| D6 | The subset is an index file under `$HOMEDIR/datasets/…/subsets/` with 300 indices |
| B1 | Before training, the TensorBoard tab says there are no runs |
| B2 | Train runs `train.py`; the console shows the final accuracy |
| B3 | TensorBoard starts on its own 127.0.0.1 port in a sandboxed iframe |
| B4 | The board serves the run's scalars (`loss/train`, `accuracy/train`) |
| B5 | With no viewer heartbeat it stops after the idle time |
| B6 | Level 3's tests (the sanity threshold) pass: +10 |
| C1 | Preferences → Compute: the local runner (default), environments with sizes, the folder |
| C2 | Test: "Local runner works. Device: …" |
| C3 | SSH and RunPod are labelled M6; Clean is disabled while every env is in use |
| C4 | The path page's Implement button is enabled for the implementable paper |
| L390, L1280 | The Implement page has no horizontal overflow; spec, editor and results are all reachable |
| Z1 | Monaco and its worker load from the app (no CDN requests) |
| Z2 | No page errors |
| O1 | Live: Claude Code writes level 1 from the paper (spec, files, tests, pinned requirements) |
| O2 | Live: validated before it's shown |
| O3 | Live: Explain this failure on Claude Code |
