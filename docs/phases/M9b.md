# M9b: notebooks on Local / SSH / RunPod / Modal

Part of the M7–M10 plan (docs/phases/M7.md §M9b). The user's request (M7 item 2): "per-paper experiments
folders … with Jupyter-style notebooks that run on a chosen machine". The user chose M9b next on
2026-12-19, after M10.

Process: reviewed by Fable before any code (§R, 20 findings folded in); every screen is an interactive
mock the user approves first (§9b.9).

**Split** (revised after review, §R 19): each part committed and tested before the next.
- **M9b-1a**: the notebook file and editor, no kernel: its own route, cell-operation saves, safe rendering
  of the outputs a notebook already has.
- **M9b-1b**: the supervisor + kernel and the **Local** host (detached, reattach, lost kernel, Restart and
  run all, Keep alive).
- **M9b-2a**: refactor + money, no new feature: backends take a *lease* (run or session), `orphans(is_live)`,
  sessions in the cap / spend / runner removal (§R 1, 2, 4).
- **M9b-2b**: **SSH** sessions. **M9b-2c**: **RunPod** sessions, the dead-man change (§R 3).
- **M9b-3**: **Modal** sessions, designed only after a live spike the user runs (§R 5, §9b.4).

**Status (2026-12-19)**: M9b-1a built; `scripts/scenarios/m9b.sh` 22/22 headed (run order S F E M O X L);
m9a still 59/59. As built, differing from the text below:
- Routes are `GET/PATCH/DELETE /experiments/{eid}/notebook?path=…` and `POST /experiments/{eid}/notebooks`
  (the path as a query parameter, like the existing `/file` routes), and the page is
  `/journal/$expId/nb?path=…` (next to the existing `/journal/$expId`).
- The revision is `metadata.paperpath.rev` in the file; "changed outside" compares the file's hash with the
  last bytes this server wrote or read, so it is said once per outside change.
- A notebook missing nbformat 4.5 cell ids gets them written on first open (the ids the browser edits by
  must be the ids on disk).
- Notebooks over 5 MB stay out of run snapshots; `sessions/` joins the skipped folders.
- Read-only cells are coloured by Monaco's `colorize`, set to the page theme (a contrast check in m9b O5).

**Status (2026-12-20)**: M9b-1b built (Local kernels); m9b.sh 40/40 headed (run order S F E M O X L K R I A D J W,
server with `PAPERPATH_NB_IDLE_S=330 PAPERPATH_NB_LOST_S=8`). As built:
- `runners/_pp_kernel.py` (the supervisor, run by the notebook env's python; outside mypy like the run
  wrapper, tested against a real ipykernel) and `runners/_pp_kcli.py` (stdlib file protocol, imported by the
  server). `services/kernels.py` follows sessions; `0018_notebooks.sql` as §9b.3.
- Output is rebuilt from the whole out file whenever it grows and replaces the cell's outputs (stream
  messages merged, `\r` collapsed at apply time rather than at the source).
- Lost = the heartbeat hasn't moved for `LOST_AFTER_S` (35 s) of the server's monotonic clock; the heartbeat
  is at most a third of that. A crashed kernel (it died, or never started) shows as lost with its reason.
- Restart and run all after a lost kernel = start a new kernel with `run_all` (it runs once ready).
- The journal entry (`kind 'session'`) has an empty body for your notes; cells run / errors are read live.
  A note on it ticks `experiment`, like a note on a run.
- Research checklist: a finished cell ticks `experiment`; a cell that succeeds after an edit made today in
  PaperPath (`metadata.paperpath_edited`) ticks `built`.
- Not yet: the boot sweep of ended sessions' `kernels/<id>/` folders (they stay, small); "offer Restart
  after 10 s of Interrupt" (Restart is always on the toolbar); the "unreachable" state (remote only, 2b+).

**Status (2026-12-20)**: M9b-2a built (no new screen). As built in `services/remote_runs.py`:
- **Leases**: `lease_table(id)` maps `run-`/`val-` to `impl_runs` and `nbs-` to `notebook_sessions`;
  `_set_ref`, `lease_row` and `_lease_billed` read and write either, so `acquire` / `release` work for a
  session (a session's status stays the kernel's: only its ref and money columns are written there).
  Modal tags a session's sandbox `session`, and its Volume folder is `sessions/<id>`; RunPod pod names
  accept `nbs-` ids.
- **`orphans(is_live)`** on every backend, defaulting to `live_handles(c, provider)`: the ids and pod
  names of live runs *and* sessions. Before this, a Modal sweep would have ended any session sandbox.
- **Money**: `committed()` holds each live session's worst case, `month_spent()` adds what live sessions
  have cost, `reserve()` writes either table's `cost_estimate`; `remove_runner` refuses with a live session
  and archives a runner whose history has sessions (the FK is RESTRICT).
- Not yet: `/runs` listing sessions (with the first paid session, 2c).

**Status (2026-12-21)**: M9b-2b built (notebook kernels on SSH hosts). No migration (`ref_json` and
`deadline_at` were there). As built, differing from the text below:
- **One link per machine** in `services/kernels.py`: `LocalLink` (in-process) and `SshLink` (one
  `_pp_kcli` call per step over the ControlMaster ssh). The follower's step is a new `_pp_kcli poll`: the
  state *and* every open request's new bytes from the offsets asked for, in one call (16 MB a poll; base64
  over ssh). Each request's bytes are kept and its outputs rebuilt from all of them, so a follower that
  starts again (PaperPath restarted) reads from 0 and replaces the outputs once. Local uses the same poll.
  `put` over the CLI takes a list, so a batch is one call. Delays: SSH 0.5 s while bytes arrive, doubling to
  2 s while busy, 5 s idle; Local as before.
- **Shared steps in `runners/remote.py`**, used by runs and sessions alike: `ensure_env` (check + install),
  `push_tree` / `pull_tree` (both report the files moved; pulls are now `rsync -rt` for runs too: no links,
  owners or devices come back) and `start_detached` (the `trap '' HUP; exec … &` start that `start_run` had).
- **Starting on a host** returns at once ("Starting…"); the toolbar's machine line shows the step
  (connecting, environment, copying, starting). The kernel's folder is `kernels/<id>/` with the snapshot in
  `work/` (cwd; `config.json` `cwd` may now be relative to the kernel folder) and an empty `outputs/`. A start
  that fails ends `failed` with the reason in `ref_json`; the page shows a "Didn't start" pill and the reason
  (not in the mock). A start cut off by PaperPath closing is ended `failed` at boot. The local kernel folder
  keeps the staging copy and `session.log` (connect, uv's install output, volume lines).
- **Unreachable** (not a column): a host whose poll fails for 20 s (`PAPERPATH_NB_UNREACHABLE_S`) shows "Can't
  reach the kernel" with a band; that time doesn't count towards lost, the heartbeat window restarts when it
  answers, and past the deadline it's ended lost. Run, Restart, Push and Pull say they can't reach it (502).
- **Ending**: the session is marked ended first (the toolbar frees at once), then `outputs/` is pulled once
  into `sessions/<id>/outputs/` and the volumes come home, for every end reason (stop, idle, deadline, lost),
  rather than pull → release → ended. The 200 MB limit is per file (`--max-size`), not a total.
- **Volumes**: `VolumeSync` driven by the kernel manager (sharing the runs' per-host cache locks); a volume's
  `{run}/../../volwork/…` path becomes `{kdir}/../../volwork/…`, which the supervisor fills in; `work/volumes`
  links to the session's `runs/<id>/volumes/`, as a run's `volumes/` does.
- **Journal**: a host session's entry names the host and lists what `outputs/` held once back.
- **Tests**: `tests/backend/unit/test_kernel_links.py` (ids, quoting, one call per step, a missing folder vs
  a silent host), `_pp_kcli` poll and list put in `test_kernel_supervisor.py`;
  `tests/backend/integration/test_kernels_ssh.py` over the user-space sshd (start, run, Push, Pull, restart
  PaperPath mid-cell → output once, unreachable then back, Stop pulls and versions the volume, killed
  supervisor → lost, idle, deadline, a refused host → failed). `m9b.sh` section H (headed, 390 and 1280 px):
  m9b 54/54 (run order S F E M O X L K R I A D J W H; the server also gets `PAPERPATH_SSH_CONFIG=$WORK/sshd/ssh_config`),
  m9a 60/60, m9c 30/30; the backend suite 1290 passed.
- Not yet: removing a host's `kernels/<id>/` after the session (they stay, small); the poll touching
  `.heartbeat` (a pod's dead-man, 2c); RunPod and Modal in the machine choice ("come next").

**Status (2026-12-22)**: an ended SSH session's host folder is cleared. Once its `outputs/` is home (and
its volumes synced), `kernels/<id>/` on the host is deleted by `_pp_kcli remove`, sent on stdin so an older
copy on the host doesn't matter. The helper checks the target on the host first: a session id
(`nbs-` + 12 hex), a real folder named `kernels`, and exactly `<kernels>/<id>`, a real folder, not a link
out; anything else is refused (exit 3, logged, the folder left). `shutil.rmtree` removes links inside
(`work/volumes`) without following them, so the volume copies under `runs/<id>/` stay. When `outputs/`
couldn't be brought home nothing is deleted and the session log says "Files left on <host> at
<runner folder>/kernels/<id>"; the journal already says outputs/ couldn't be pulled. The session gets
`host_cleared` in `ref_json`. At PaperPath's start, and when a kernel starts on a host, ended SSH sessions
not yet cleared are swept the same way (those whose outputs came home, or whose kernel never started);
folders of sessions PaperPath doesn't know as ended are never touched. RunPod pods are released, folder
and all; Modal is unchanged. Tests: `tests/backend/unit/test_kcli_remove.py`,
`tests/backend/integration/test_kernels_host_cleanup.py`, and the SSH kernel tests now check the folder
goes after Stop, a lost kernel and an idle end.

**Status (2026-12-21)**: M9b-2c built (notebook kernels on RunPod). No migration (`price_per_hr`,
`cost_estimate`, `cost_actual` and `ref_json` were there). As built, differing from the text below:
- **Same steps as SSH**: the pod is one `RunpodBackend.acquire` (as a run's), then the shared `_set_up`
  (environment, staging, push, `start_detached`) over `SshLink`, which for RunPod touches
  `<kernels>/.heartbeat` on every `_pp_kcli` call. Transfers run under `Remote.beating`, as runs do.
- **Confirmation**: `PaidConfirmDrawer` gets a session mode (idle 15/30/60/120 min, stop after 1–24 h, the
  choices the per-run limit allows); the estimate's `session` reply carries `max_deadline_minutes`
  (budget ÷ price, ≤ 24 h) and a too-late stop is refused with that reason ahead of the cap's. The idle
  limit is 5–240 min, the stop 10–1440 min (422 outside). `admit()` reserves `cost_estimate` in the insert
  transaction, as for runs; a start without a confirmation is 409.
- **The kernel's deadline** is the pod's minus max(5 min, the sync reserve), so `outputs/` comes home before
  RunPod's `stopAt`.
- **Dead-man**: busy also while a supervisor's `state.json` says alive with a fresh heartbeat; it waits the
  grace from the newest of a kernel's `ended_at` and the state files. On exit it also kills
  `kernels/nbs-*/_pp_kernel.py`. Its `pkill` patterns are now `_pp_remote[.]py` (the old text matched every
  dead-man's own command line; runs too).
- **Release checks `gone` first** (runs too): a pod RunPod already ended is marked terminated with no
  `released_at`, so billing ends when the pod did, not at the release. A session's `bill_bound` (in
  `ref_json`) is the kernel's end + grace; a lost pod with nothing queued gets last activity + idle + grace
  (§R 12); `run_cost` stops there.
- **Unreachable pods**: every 30 s the follower asks RunPod whether the pod is gone; gone → lost.
- **Stop while starting** cancels the start and ends the session `stopped` (the pod released).
- **The follower wakes on Run** (an event per session) instead of finishing its idle wait: the dry-run
  latency check went from p95 4 s to p95 ≈ 1.5 s.
- **/runs** lists every notebook session (Local, SSH, RunPod) as type "notebook" with a Stop button; the
  month's RunPod spend includes live sessions (their cost so far, written every 60 s).
- **Live check**: `uv run python scripts/runpod_smoke.py --session` (cheapest CPU machine, 20 s of ticks every
  0.5 s, p50/p95/max print → applied, Stop, pod gone); `--fake` runs it against the fake API.
- **Tests**: `tests/backend/unit/test_runpod_sessions.py` (the real DEADMAN with a live and a stale
  supervisor, `run_cost` bound, limits); `tests/backend/integration/test_kernels_runpod.py` (confirm, cap with
  a live session, remove refused, PaperPath closed past idle + grace with the pod still on, boot sweep spares
  it, Stop pulls then releases, spend; idle-out while closed → pod ends a grace later and is billed to then;
  a lost pod's bound). m9b.sh section P (headed, 390 and 1280 px).

**Status (2026-12-22)**: M9b-3 built (notebook kernels on Modal), per §9b.4a as amended by §R3 and the follow-up
results. Migration `0021_notebook_outbox.sql` (`notebook_outbox`, `notebook_sessions.stdin_index`). As built,
differing from (or settling) the text below:
- **Bridge** `runners/_pp_mbridge.py` is the sandbox's main process; the kernel folder is a fresh temp folder on
  the sandbox's disk (never removed by path). Output files are copied up to their last newline, cut into
  ≤ 1 MB parts `<sid>/out/g<gen>-s<seq>/p<n:06d>.jsonl` on the sessions Volume; a finished request also gets an
  `index.json` (state.json lists open requests and those finished in the last 10 min, ≤ 200). Commit cadence as
  R3-4; heartbeat commit every 10 s. On the kernel's end: last copy, `outputs/` copied, final state, commit,
  exit. Executes for an old gen, or stranded by a restart race, get an `aborted` done line.
- **Paths**: everything of a session is `<sid>/…` on `paperpath-<install>-sessions` (mounted at `/pp/sess`;
  the working copy at `<sid>/boot/`). `remove` accepts `runs/<run>` or `nbs-…` only (`modal_client.removable`);
  release catches every refusal (the old escaping `RemoteError` is gone). The Modal sweep also drops `nbs-…`
  folders no live session owns (non-recursive listing; sessions ended within the hour are spared).
- **Mac side** `kernels.ModalLink`: reads `state.json` (≤ 64 KB, no NULs), acks the outbox, resends unacked
  messages after 15 s (60 s for a push piece), reads parts 8 at a time into the mirror
  `kernels/<sid>/gen-<n>/out/<seq>.jsonl` (bookkeeping in `mirror.json`, cut back after a crash) and hands it to
  `_pp_kcli.poll`, so `_apply_outputs` is unchanged. No new state.json for 60 s: Modal's `poll` decides
  (running → unreachable; ended → the last commit, else `crashed`). The follower polls fast until the kernel is
  first ready (all machines).
- **stdin**: one cached writer per sandbox; a writer PaperPath didn't create starts at the stored index + 1 000;
  a failed write keeps its index. `sandbox_v2` is set off once in `ModalClient.__init__`.
- **Push files** goes over stdin in 192 KB pieces through the outbox (≤ 5 MB a push, 413 above); changes are
  by content hash against `pushed.json`. **Pull outputs** sends `pull`, waits (≤ 2 min) for `pulled` in
  state.json, then downloads `<sid>/outputs/`. **Stop** sends `shutdown`; after 90 s without an end, the
  sandbox is terminated.
- **Kernel deadline** = sandbox creation + Modal's timeout − 2 min (the estimate adds that margin to "at most").
- **Volumes** don't attach to Modal kernels yet (409 at start, as for Modal runs).
- **UI**: Modal in "Where it runs" ("paid · output every few seconds"); the session drawer's lag `Callout`,
  Modal's file and image lines, "the sandbox ends when the kernel stops".
- **Live check** (the user runs it): `uv run python scripts/modal_smoke.py --session` (one small CPU sandbox,
  ~10 min, cents): latency of 40 ticks, the time of one state read and one listing, Push, Pull, a PaperPath
  restart mid-session (the stdin index jump, F5), Stop; saved to `~/.paperpath/spikes/modal-session-*.json`.
  `--session --fake` runs it on FakeModal.
- **Tests**: `tests/backend/unit/test_modal_link.py` (parts in order, bounded, NUL and over-length refused,
  mirror recovery, oversized state, end from Modal), `test_modal_client.py` (V1, sessions Volume, the stdin
  writer and its index, bounded reads, removable paths); `tests/backend/integration/test_kernels_modal.py`
  (FakeModal with commit semantics, dropped commits, a failed stdin write, restart with a fresh writer, push,
  pull, Stop and billing; a sandbox ending under a live kernel; the folder sweep; volumes refused).
  m9b.sh section Q (headed). Full suite 1311 passed; m9b 78/78 headed (S…P Q), m9a 60/60, m9c 30/30;
  `modal_smoke.py --session --fake` 10/10.

## 9b.0 What exists today (read from the code)
- **Experiments** (`services/experiments.py`): a folder `~/.paperpath/experiments/<id>/`; the editor opens
  `EDITABLE` text files ≤ 1 MB (`:27-28`, `:277`, `:305`) through `PUT /experiments/{eid}/file`
  (`api/journal.py:209-214`, a plain `write_text`, `:319-328`); a run snapshots the tree minus `SKIP_DIRS`
  (`:31`, `:398-401`). The Files card (`routes/journal/Experiment.tsx:186`) is a two-column card with a
  340 px editor pane (`:232`, `:265`); `CodeEditor` is **Monaco** (`components/impl/CodeEditor.tsx`).
- **Runner interface** (`runners/base.py`, `services/remote_runs.py`): backends `SshBackend` (`:721`),
  `RunpodBackend` (`:799`), `ModalBackend` (`:979`), one driver `Remote` (`:1250`). **They are tied to
  `impl_runs`**: `acquire(rid, spec)` writes the run's ref (`:688-694`, `:828`, `:1023`), `release` reads
  and writes `impl_runs` (`:902-930`, `:1184-1212`), Modal creates the sandbox in `start` with the wrapper
  as its command (`:1063-1085`), `estimate_for` takes the run's timeout (`:603-652`). Run ids are baked
  into validators (`remote.py:107`, `:474`; `runpod._RUN_NAME`, `runpod.py:40`; `modal_client.py:338`;
  `experiments.run_dir_for`, `:377-381`).
- **`orphans()` takes no argument** (`:795`, `:932`, `:1214`) and computes "live" from `impl_runs` alone
  (`:937-941`, `:1221`); Modal ends any sandbox of this install not tagged with a live run (`:1229-1232`).
  The sweep runs at boot (`runtime.py:113-122`) and from `POST /runners/{provider}/sweep`. M9a.md:68-70
  specified `orphans(is_live)`; it was never built.
- **Money**: `committed()` / `month_spent()` sum `impl_runs` (`:382-409`); `reserve()` writes
  `impl_runs.cost_estimate` (`:416-428`); RunPod clamps to the per-run budget (`runpod.py:172`);
  `remove_runner` checks live runs, then deletes the runner and its keyring secret (`:130-150`).
  `PaidConfirmDrawer` is the one paid confirmation (design-system.md:101).
- **RunPod dead-man** (`runpod.py:53-100`): busy = a `runs/*/wrapper.pid` or a `.heartbeat` newer than
  120 s, touched only by a connected server (`remote_runs.py:891`, `:1370`); idle limit `PP_IDLE_S` 900 s;
  its exit pkills `_pp_remote.py`. Pods have no persistent volume (`runpod.py:10`).
- **Modal** (`modal==1.7.1`): `Adapter.exec` hydrates the sandbox each call and returns nothing
  (`modal_client.py:299-309`); M9a's live run saw `exec` hang (`:121-131`). SDK: `Sandbox.exec` has no
  `stdin=` (stdin is `process.stdin.write/write_eof/drain`), `text=False` gives bytes; filesystem reads are
  exec calls too.
- **Envs** (`runners/envs.py`): `normalise` adds pytest and `env_hash` hashes the result (`:39-53`);
  `clean_envs` / `compute_summary` protect levels' and experiments' hashes (`impl.py:1470-1497`).
- **Not present**: no `nbformat`, `ipykernel`, `jupyter_client` dependency; nothing reads `.ipynb`.

## 9b.1 The notebook file (M9b-1a)
- A real `.ipynb` (nbformat 4.5) in the experiment folder; it opens in Jupyter too. "+ Notebook" makes
  `untitled.ipynb` (or the name given) with one empty code cell. Read and written with **`nbformat`**
  (latest stable on PyPI at build time, pinned). Cells get `id`s on first save if missing.
- **`.ipynb` is not `EDITABLE`**: it has its own endpoints (`GET/PATCH /experiments/{eid}/notebooks/{path}`)
  and path check: on every server write the path must resolve inside the folder and not be a symlink.
  `delete_file` refuses a notebook with a live session.
- **Cell operations, merged by the server** under a per-notebook lock (read → modify → tmp + `os.replace`):
  `set_source(cell_id, text)`, `insert(after_id, type)`, `delete(cell_id)`, `move(cell_id, after_id)`,
  `set_type(cell_id, type)`. The browser never sends the whole file, so a source save and an output write
  never clash. The **revision** is a server counter of source/structure changes, returned on every save
  and event; a stale op on a deleted cell is refused per op, not per file.
- **External edits** (Jupyter, an editor): the server keeps a hash of what it last wrote; if the file
  differs it re-reads and merges by cell id, then tells the browser to reload ("changed outside PaperPath").
- **Caps**: text output ≤ 1 MB per cell (cut with a note), image ≤ 2 MB, outputs per cell ≤ 5 MB, file
  ≤ 25 MB (refused with a sentence). Enforced in the kernel too (§9b.2).
- **Runs**: snapshots keep notebooks as they are, except a notebook over 5 MB, which is left out with a
  note in the run log (runs never execute notebooks); `SKIP_DIRS` gains `sessions`.
- **Rendering** (§9b.6): outputs a notebook already has are shown safely in M9b-1a, before any kernel.

## 9b.2 The supervisor and the kernel (M9b-1b)
- **Kernel = `ipykernel`** (decision, §R 10): standard Jupyter semantics for `!cmd` and C-level output (fd
  capture), `%matplotlib inline`, interrupts, rich display, `input()` refused (`allow_stdin=False`). The
  session env adds `ipykernel` + `jupyter_client` (pinned, latest on PyPI at build time).
- **`_pp_kernel.py` supervisor** (generated, like `_pp_remote.py`): the process PaperPath starts, detached
  (`setsid`, own group) on every target, Local included. It starts ipykernel as a **child in its own
  process group** on localhost and bridges files ↔ ZMQ with `jupyter_client`. It owns idle, deadline,
  heartbeat and `state.json`. PaperPath never sends a shell `kill` or reads a pid from disk to signal.
- **Directory** `kernels/<session id>/` (local: the experiment's `.paperpath/kernels/`; remote: under the
  runner folder):
  - `state.json`: alive, gen, ready, busy, last_activity, heartbeat (every 10 s), keepalive_until, end
    reason (`stopped | idle | deadline | crashed`) when it ends. `log.txt` for the supervisor itself.
  - `gen-<n>/in/<seq>.json`: `execute {seq, batch, cell_id, code}` (≤ 256 KB on every target). Written
    atomically (tmp + rename). `ctl/<n>.json`: `interrupt | restart | shutdown | keepalive`.
  - `gen-<n>/out/<seq>.jsonl`: one `ensure_ascii` JSON line per message, each with `seq` and `cell_id`:
    `stream`, `display {mime bundle}`, `error`, `done {execution_count, status: ok|error|aborted}`.
- **Restart** = the supervisor kills its child's group and starts a new kernel in `gen-<n+1>/` (stale
  requests of the old gen are never run). The session, machine and billing go on, Modal included.
- **Interrupt** = the supervisor sends SIGINT to the kernel through `jupyter_client` (ipykernel only acts
  while code runs). If the cell hasn't stopped after 10 s the UI offers **Restart**.
- **Batches**: Run all / Restart and run all send one batch; on an error or interrupt the supervisor writes
  `done {aborted}` for the rest of the batch (Jupyter's behaviour), so "stops at the first error" holds
  with PaperPath closed.
- **Output at the source**: streams coalesced, `\r` collapsed (tqdm), per-cell caps enforced; past the cap
  the cell's output stops with a note and the cell keeps running.
- **Timers** (§R 11): idle uses `time.monotonic()` on Local (a Mac waking from sleep doesn't count as idle)
  and wall clock on paid machines; the idle clock starts when the kernel is ready. The deadline is wall
  clock. **Keep alive** writes a keepalive (bounded by the deadline); the UI shows the idle countdown in
  its last 5 minutes and warns at deadline − 10 min. Extending a deadline is not in M9b.
- **Applying output, idempotently** (§R 7): each request is recorded in `notebook_requests (session, gen,
  seq, batch, cell_id, state)` **before** its file is written. The reader consumes bytes up to the last
  newline only; transports return bytes. Finished cells are stamped `metadata.paperpath = {session, gen,
  seq}`. On reattach the current seq's out file is replayed from byte 0 and *replaces* that cell's
  outputs, and `in/` / `out/` are reconciled with the table, so a crash between the `.ipynb` write and the
  DB write neither duplicates nor drops output.
- **Lost kernel**: no heartbeat past its window, the process/machine gone, and no end in `state.json`. The
  session ends `lost`; cells run in it are marked **stale** (outputs kept, greyed); queued requests are
  aborted; the notebook offers **Restart and run all** on a new kernel.
- **Env scrub**: the kernel's env is built from the wrapper's allowlist (`remote.py:43`), not inherited
  (no API keys, no `HF_TOKEN`; `HF_TOKEN` in kernels is not in M9b).

## 9b.3 Sessions
- **Table** `notebook_sessions` (`0018_notebooks.sql`, domain `09_journal`): `id ('nbs-'+12 hex),
  experiment_id → experiments ON DELETE CASCADE (experiment removal refuses while one is live), notebook,
  runner_id NOT NULL → runners ON DELETE RESTRICT, kind, status (starting | ready | ended), end_reason,
  ref_json, env_hash, idle_timeout_s, deadline_at, price_per_hr, cost_estimate, budget_cap, cost_actual,
  gen, last_seen_at, last_activity_at, started_at, ended_at`. `busy` is not stored (it's the kernel's).
  A **UNIQUE partial index** on `(experiment_id, notebook) WHERE status != 'ended'` (one live session per
  notebook, even from two tabs). Plus `notebook_requests` (§9b.2). `journal_entries.session_id` with a FK,
  an index and a unique index (as `run_id`); `KINDS` gains `session`; `entries()` joins it.
  `sql/schema/09_journal.sql` and the models regenerated.
- **Runs and sessions** on one experiment are independent (each paid one has its own machine). The session
  poller doesn't use `Owner.busy_key`, so it never blocks or replaces a run. `Manager.shutdown` cancels
  pollers without stopping kernels; `sweep_interrupted` ignores sessions; a boot sweep removes local
  `kernels/*/` no live session owns (after checking `state.json` says ended).
- **Environment** (§R 13): a session env is `normalise(reqs + [ipykernel, jupyter_client pins])`, its own
  hash (exercise envs and Modal images unchanged); a second env per target (a second image on Modal; setup
  billed on RunPod, said in the drawer). Start kernel goes through the same "install first" gate as runs
  (`impl.py:977-980`). `clean_envs` and the summary protect live sessions' hashes. `%pip install` →
  "add it to requirements.txt and restart"; editing `requirements.txt` mid-session shows "restart to use it".
- **Starting**: Local and SSH free and immediate (Local idle 2 h, no deadline; SSH idle 2 h, deadline
  12 h). RunPod and Modal through **`PaidConfirmDrawer` in a session mode**: machine, idle timeout
  (default 30 min), hard deadline (default 4 h, ≤ 24 h, and ≤ the per-run budget ÷ price, shown), "it bills
  while it's on, idle or not", the worst case = rate × deadline, the month's spend with live sessions.
- **Working copy**: Local runs in the experiment folder itself. Remote: the run snapshot rule (50 MB) is
  pushed to `kernels/<id>/work/` at start; **Push files** re-sends changed files (never deletes); **Pull
  outputs** brings `outputs/` into `sessions/<id>/outputs/` (200 MB); Stop pulls once before release.
- **Stop**: `shutdown` ctl → 10 s → the supervisor kills its group → pull → release → cost to spend →
  ended `stopped`. Paid: if the kernel can't be reached, Stop falls back to terminating the machine.
- **Journal**: an ended session writes one entry (`kind 'session'`: machine, duration, cost, end reason,
  notebook, cells run / errors, files pulled). **Runs page**: `/runs` and the month's spend union runs and
  sessions (type "notebook").

## 9b.4 Transport per backend (one `_pp_kcli.py`)
One small CLI `_pp_kcli.py put | get | state | ctl` (stdin/stdout, bytes) used everywhere: called as a
function on Local, over ssh on SSH/RunPod, through `exec` on Modal; one set of unit tests covers it.
- **Local**: in-process; 250 ms while busy, 5 s otherwise.
- **SSH / RunPod**: one ssh call per poll over the ControlMaster (the poll also touches `.heartbeat`); 500 ms
  while bytes arrive, backing off to 2 s when none do; 5 s idle.
- **RunPod dead-man** (§R 3): busy also = a supervisor with no end in `state.json`; it exits a short grace
  (10 min) after a kernel ends (time to pull); its exit also stops `_pp_kernel.py`. Sessions pass
  `PP_IDLE_S` as a boot allowance only. Tested with the real `DEADMAN` in `fake_runpod`.
- **Billing a lost pod** (§R 12): the server stores `last_seen_at` and whether anything was queued; before
  calling a pod lost it checks the pod; if the kernel was idle when last seen, billing is bounded by
  `last_activity + idle_timeout + grace`, else by `billed_until`.
- **Modal (M9b-3)**: no `exec`; see §9b.4a.
- **Orphans** (M9b-2a): `orphans(is_live)` with `live_handles(c, provider)` reading runs and sessions;
  sandboxes tagged `{paperpath, session}`, pods named with the session id (`_RUN_NAME` accepts `nbs-…`);
  sessions reattach **before** the boot sweep; an ended session's machine is swept as before.

**Live check (2026-12-22, the user ran `scripts/runpod_smoke.py --session`, `runpod-session-20261222-100853.json`)**:
RunPod CPU pod (2 vCPU, 4 GB, $0.06/hr), kernel ready in 31 s; a cell printing every 0.5 s for 20 s: all 40
lines arrived, output latency p50 1.27 s, p95 1.95 s, max 2.16 s (pod clock offset 0.22 s corrected); Stop
pulled outputs and released the pod; cost $0.0011.

**Live check (2026-12-22, the user ran `scripts/modal_smoke.py --session`, `modal-session-20261222-114935.json`)**: 10/10
checks. Modal CPU sandbox ready in 30 s (image build included); 40 of 40 lines arrived, output latency p50 9.4 s,
p95 12.1 s, max 12.5 s; one state.json read p50 1.34 s vs one folder listing p50 0.39 s; Push → kernel sees the file
13.0 s; Pull 7.6 s; PaperPath restart → same kernel answers in 8.7 s (stdin index 6 → 1007); Stop 20.4 s, nothing left
running; cost $0.0075.

## 9b.4a Modal transport without `exec` (redesigned 2026-12-21, Fable-reviewed §R2)
**Why.** The user's live spike never got one `exec` through: `exec` in modal 1.7.1 (both sandbox
implementations, `exec_via_tcr`) connects straight to the sandbox's own host `task-….w.modal.host`, and
the user's router answers REFUSED for those names (1.1.1.1 / 8.8.8.8 resolve them). Creating sandboxes,
Volumes, file reads and terminate go through `api.modal.com` and worked. Any user behind such a resolver
would have no notebook on Modal, so M9b-3 must not depend on `exec`. M9a's "exec hangs" was probably the
same thing. Runs' Stop keeps exec-then-terminate; its error names the DNS cause (`mapped()` case).

**Two candidates were measured** (kept for the record; the decided design follows the results). Both keep
the supervisor (§9b.2) file-based and add a **bridge** inside the sandbox (only on Modal).

**A. Main-process stdio on a V1 sandbox (preferred).** On V1 sandboxes the main process's stdin and
stdout go through `api.modal.com`: `SandboxStdinWrite` (ordered by `index`) and `SandboxGetLogs`, resumable
from `last_entry_id` (`modal/io_streams.py:34-50`, `:785-800`; `sandbox/_impl_v1.py:275-293`). V1 is what
GPU sandboxes get anyway and is chosen for CPU with the `sandbox_v2` setting off (`sandbox/_sandbox.py:108-
114`, `config.py:511`). The sandbox's main process is the bridge: stdin lines are `in` messages, stdout
lines are `out` messages (JSON, one per line, ASCII). Nothing in the sandbox holds Modal credentials it
uses, no `modal` in the image, no pickle, nothing to delete afterwards. Risks the spike must settle (S0):
log retention and resume after minutes away, rate limits, ordering, 1 MB intact, a 30-minute stream, and
whether stdout logs are kept/shown elsewhere (Modal dashboard: kernel output would be visible there; said
in §9b.6). If V1 stops being selectable in a later SDK, B is the fallback.

**B. A named `modal.Queue` per session** (`pp-<install>-<session>`, < 64 chars) with `in`, `out` and
`state` partitions, used by the bridge with the container's own identity. Only if A fails, and only if
Q0 shows that identity can't reach anything beyond its own session queue (see the credential rule below).
- Reading never goes through `Queue.get` (it always unpickles, `queue.py:495,521`): the adapter calls
  `QueueGet` itself on Modal's event loop (via the SDK's synchronicity wrapper, `retry=None, timeout≈60`)
  and decodes each value by **hand-parsing the fixed pickle frame** for `bytes` (PROTO 4, FRAME,
  SHORT_BINBYTES/BINBYTES, MEMOIZE, STOP) with length checks; anything else is refused. No Unpickler.
- `modal` for the bridge lives in its own `--target` dir, not in the kernel's env (no dependency clashes,
  env hash unchanged).
- Lifecycle: created (`allow_existing`) before the handle insert; deleted in `_end` and by the sweep
  (`queue_list` filters by prefix client-side); `queue.Full` / `queue.Empty` mapped.

**The credential rule (both).** Kernel code runs as the same user as the bridge, so anything the bridge's
Modal identity can do, a notebook can do. With A the bridge uses no Modal API at all. The spike still
probes, from kernel-level code, what a sandbox's identity can do (list queues, open the install's Volume,
look up a Secret by name, create a sandbox); the result is stated in §9b.6 and in the session drawer.


**Spike results** (2026-12-21, the user's live run; `modal-spike-20261221-190909.json`):
- **B is out**: inside a sandbox `MODAL_IS_REMOTE` is unset and every Modal call fails `AuthError: Token
  missing`. A sandbox's code has no Modal identity at all (good: kernel code can't touch the account), so B
  would need the user's token in the sandbox, which the credential rule forbids.
- **`exec` hung** (E0, 20 s cap), as expected on this network.
- **A, stdin** (PaperPath → sandbox): reliable. 200 round trips, none lost or reordered, p50 0.70 s, p95
  2.1 s, max 9.3 s, with the core busy; 1 MB in 32 KB lines intact (16 s, ~64 KB/s).
- **A, stdout** (sandbox → PaperPath): **lossy**. A burst of 6 000 short lines delivered 5 679 (in order,
  gaps); 1 MB as 32 lines of 64 KB never arrived intact (300 s); a 1-line-a-second stream delivered all
  1 800 lines but with a 41.7 s stall; a fresh reader replays from the start while the sandbox lives, but
  after it ended got only 928 of 1 800 lines, not from the start.
- **Volume** (M9c's results): append + rename never torn from the Mac; `sync` makes writes visible in
  ~0.4 s (small) to ~7 s (50 MB).
- **Consequence**: stdin carries requests (small, acked, resent); **output goes through the Volume**: the
  supervisor's `out/<seq>.jsonl` and `state.json` live on the Volume and the bridge runs `sync` about once a
  second while a cell runs (and on each `done`); PaperPath reads them with the Volume API (`read`), which
  is exactly the existing file protocol and reader. stdout carries only a tiny "something changed" hint,
  never data, so its loss costs latency, not output. To settle before building: the stdout line-size limit
  and whether stdout drops lines at a steady few per second (not needed if it is only a hint); reading a
  growing file through the Volume API every second (cost, rate limits).

**The design (decided after the spike; Fable review §R3).** Requests go in over the main process's stdin;
output and state come back as files on the Volume, read through the Volume API. stdout is not used.
- **Sandbox**: a V1 sandbox. PaperPath's Modal client sets `sandbox_v2` off for every sandbox it creates
  (runs included: they need nothing V2 has; the live smoke re-checks runs). If a later SDK drops V1, M9b-3
  is redesigned, not forced. Image: the session env (§9b.3); nothing Modal-specific inside.
- **Main process = the bridge** `_pp_mbridge.py` (generated, Modal only). It starts `_pp_kernel.py` as a
  child with its directory `kernels/<sid>/` on the sandbox's **local disk** (fast, unchanged protocol), and
  mirrors to the Volume under `sessions/<sid>/`.
- **In (stdin)**: one JSON line per message `{id, kind, …}`: `execute {gen?, seq, batch, cell_id, code}`
  (≤ 256 KB), `ctl {interrupt | restart | shutdown | keepalive}`, `push {n}`, `pull`. The bridge writes
  executes to `gen-<n>/in/<seq>.json` and ctl to `ctl/<id>.json` (named by id, Fable R2-6), and records
  applied ids in `sessions/<sid>/applied.json`; a repeated id is ignored. 2 MB buffer per write (SDK).
- **Acks**: `state.json` (below) carries `in_applied` (the highest contiguous id). PaperPath resends
  messages not acked within 15 s (stdin itself lost nothing in the spike; resends cover a PaperPath
  restart mid-write).
- **Out (Volume files)**: the bridge copies new bytes of each `out/<seq>.jsonl` (up to the last newline)
  into **immutable parts** `sessions/<sid>/out/g<gen>-s<seq>/<offset:012d>.jsonl`, rewrites
  `sessions/<sid>/state.json` atomically (tmp + rename; the spike saw no torn reads) and runs `sync
  /pp/vol` (commit): every 1 s while a cell runs or bytes are pending, on every `done`, and every 10 s
  otherwise (the heartbeat). `state.json` = the supervisor's state + `in_applied` + per open seq
  `{gen, seq, out_bytes, done}` + `bridge_at`.
- **PaperPath reads** (worker thread, through the adapter's `read` / `listdir`, both API calls): `state.json`
  every 1 s while busy and 10 s while idle; when `out_bytes` grows, lists that seq's part folder and reads
  only parts it lacks. Parts land in the **Mac-side mirror** `kernels/<sid>/gen-<n>/out/<seq>.jsonl`,
  appended only when the part's offset equals the mirror's size (duplicates ignored, gaps wait for the next
  listing); the existing reader (`_apply_outputs`) reads the mirror unchanged. A cell is finished only when
  the mirror reaches `out_bytes` of a `done` seq, so nothing is lost at the tail (R2-5).
- **Nothing to replay**: parts stay on the Volume until the session ends, so a reattach after a PaperPath
  restart re-lists and fills the mirror (R2-4); the parts folder is removed when the session ends, after
  the last read.
- **The Mac doesn't trust the sandbox** (R2-8): part names must match the pattern and be in order; a part
  ≤ 1 MB, a seq ≤ `CELL_CAP` + 64 KB, `state.json` ≤ 64 KB; only seqs open in `notebook_requests` are read;
  billing and "ended" come only from `Sandbox.poll()`.
- **Files** (R2-9): the working copy is uploaded before the sandbox starts (mounted, as runs). **Push
  files** mid-session: uploaded to `sessions/<sid>/push/<n>/` through the API, then `push {n}`; the bridge
  copies it into the work dir once it sees it. Whether a running sandbox's mount sees an outside upload
  without `reload()` (which needs a Modal identity the sandbox doesn't have) is spike F2; if it doesn't,
  Push files sends files over stdin (≤ 5 MB a push, at the measured rate) or isn't offered on Modal.
  **Pull outputs**: `pull` → the bridge copies `outputs/` to `sessions/<sid>/outputs/` and commits; PaperPath
  downloads it (the measured rate shown for large pulls). **Stop**: `shutdown` → wait (≤ 60 s) for
  `state.json` to say ended after the final pull → `Sandbox.terminate`.
- **Liveness**: "can't reach the kernel" when `state.json`'s `bridge_at` hasn't moved for 60 s while
  `Sandbox.poll()` says running (background commits happen within ~7 s anyway).
- **Adapter and fake**: no new SDK surface (read, listdir, upload, create, poll, terminate, and stdin write:
  `Sandbox.stdin` added to `USES`). `FakeModal` gains stdin to the main process, commit semantics for
  `sessions/` (already planned for M9c), and injected loss of a commit.
- **Runs**: Stop keeps exec-then-terminate (the DNS message added). A graceful Stop for runs over stdin is
  a possible follow-up, not M9b.

**Changes from Fable §R3** (these override the bullets above where they differ):
- **One stdin writer per sandbox, index persisted** (R3-1): a new handle's writer starts at index 1
  (`io_streams.py:745`) and `from_id` makes a new one, so the adapter keeps one cached writer per sandbox
  behind a lock, stores the next index in the session row, restores it after a PaperPath restart (private
  `_index`, listed in `USES`), and on a failed write resends the same index and bytes. Spike F5 settles what
  the server does with a repeated index and a gap; if it rejects or drops them unrecoverably, a restart of
  PaperPath ends the Modal session (output kept) instead.
- **Outbox** (R3-2): `notebook_outbox (session_id, id INTEGER, body, acked_at)`, ids allocated in the same
  transaction as the request (ctl included); the bridge applies only `id == in_applied + 1` and buffers
  later ones, so resends can't reorder a `restart` and an `execute`. Unacked rows are resent after a
  restart. Applied ids live in the bridge's memory (R3-10: its death ends the sandbox anyway).
- **Gen** (R3-3): an execute carries the gen PaperPath believes current; the bridge answers one for an old
  gen with an `aborted` done part, so no request is stranded.
- **Parts** (R3-4, R3-5, R3-9): byte ranges of `out/<seq>.jsonl` (not line-aligned; the mirror reader
  already stops at the last newline), ≤ 1 MB, numbered sequentially `p<n:06d>` and written tmp + rename;
  `state.json` lists per seq `{parts, out_bytes, done}` and the bridge sets `done` only after copying
  through the done line. PaperPath reads part n+1 only after part n, accepts it only if its length matches
  `out_bytes` bookkeeping, otherwise retries next poll. **No `listdir`** in the loop. Commit cadence: every
  1 s for a cell's first 30 s, then when 4 KB or 5 s has accumulated; a cap on parts per seq.
- **Bounded reads** (R3-6): `read(path, max_bytes)` stops iterating at the cap; NUL padding and length
  mismatches are rejected.
- **`sandbox_v2`** (R3-7): set once when the adapter is built, never toggled; `find` lists under both
  settings while any V2 handle is live (spike F6 checks whether the V1 list RPC sees V2 sandboxes); a unit
  test asserts the create path picks V1.
- **Cleanup** (R3-8): `ModalClient.remove` (and the fake, with the same check) accepts `sessions/nbs-…`;
  the existing `RemoteError` escaping `remote_runs.py:1333` is fixed; a boot sweep removes unowned
  `sessions/*` with a non-recursive listing.
- **Readiness** (R3-11): nothing is sent until the first `state.json` with `bridge_at`; the bridge survives
  stdin EOF. Spike F7 writes immediately after `create`.
- **ctl file names** (R3-12) zero-padded so filename order is id order.
- **Commit scope** (R3-13): the bridge's `sessions/<sid>` is a second, sub-path mount and it runs `sync` on
  that mount only; spike F8 checks a Volume can be mounted twice and whether `sync` of one mount waits on
  dirty data in the other. If not, the liveness window grows while a commit is in flight.

**Follow-up results** (2026-12-21, the user's live run, `modal-spike-20261221-200257-follow-up.json`, ≤ $0.41):
- **Latency** (F1a): stdin request → state + part committed in the sandbox → readable on the Mac: p50 7.7 s,
  p95 11.3 s, max 13 s, none missed. F1b (30 min, commit a second): no API errors or throttling, every
  state's part readable, but each Mac-side Volume `read` takes ~3 s on this link (262 loop turns in 30 min),
  so state age on first sight p50 6.1 s, p95 9.1 s. **Output on Modal arrives in ~6–12 s steps** here.
  Next: change detection by a single non-recursive `listdir` (one RPC) instead of reads, reads in parallel;
  measured in M9b-3's live smoke.
- **Push** (F2): an upload from the Mac never appeared in the running sandbox's mount (no `reload()`
  without an identity) → Push files goes over stdin: 248 KB/s with 256 KB lines, intact (F3); cap 5 MB.
- **stdin handles** (F5): a write through a fresh `from_id` handle (index back at 1) was **silently
  dropped**; the create handle kept working; a gap of 5 in the index was accepted. → persist the next
  index, and after a PaperPath restart set the writer's index to the persisted value + 1 000 (gaps are fine,
  repeats are lost).
- **Early write** (F7): a write right after `create` arrived (the agent was up after 1.7 s).
- **V1/V2 listing** (F6): a V2 sandbox is found by tag with `sandbox_v2` off → no dual listing needed.
- **Two mounts** (F8): refused ("the same Volume cannot be mounted in multiple locations") → session I/O
  uses its own Volume per install, `paperpath-<install>-sessions`, mounted at `/pp/sess`; `sync /pp/sess`
  commits only it, never the user's dirty data.
- **Half-written files** (F9): a 120 MB file written slowly without `sync` was never seen partial on the
  Mac (parts still use tmp + rename).
- **100 000 files** (F4, M9c): all there (count inside 100 000; folder by folder 100 / 100 000), but a
  recursive `listdir` fails with `StreamTerminatedError: Connection lost` every time → every listing walks
  folder by folder (M9c's `listdir` and the spike's A4 "0" explained).

**Follow-up spike** (the user runs it, ~40 minutes, cents; `scripts/modal_spike.py --follow-up`):
- F1a: stdin message → state.json + part committed → read from the Mac (latency, 60 times).
- F1b: 30 minutes of the real call pattern in its own sandbox (commit every second, read state.json every
  second from the Mac): API errors, throttling, state age. Runs alongside the rest.
- F2: a file uploaded from the Mac while the sandbox runs: does the mount show it without `reload()`.
- F3: stdin with 256 KB and 768 KB lines.
- F4: the 100 000-file folder: the real error of a recursive listing, folder-by-folder count, count inside.
- F5: stdin across handles: write via the create handle; write via a `from_id` handle (index restarts at
  1); write again via the first; a deliberate index gap. Which messages arrive.
- F6: a V2 sandbox alive while listing with `sandbox_v2` off: is it found by tag.
- F7: a stdin write straight after `create`, before the process is up: does it arrive.
- F8: the Volume mounted twice (whole + `sessions/x` sub-path): allowed? `sync` of the small mount while
  500 MB is dirty on the other: how long, and is the small file visible.
- F9: a large file written slowly without `sync`: does the Mac ever see it at a partial size
  (a background commit capturing a half-written file).

## 9b.5 The notebook editor (screen)
- **Its own full-width route** `/journal/experiments/$id/nb/$path` (the Files card's 340 px pane is too
  small); the Files card lists notebooks with a "notebook" tag and opens them there; breadcrumb back.
- **Toolbar**: the kernel pill (`no kernel | starting | idle | busy | lost | unreachable`), machine, for
  paid ones cost so far and time left; Start kernel…, Run all, Interrupt, Restart, Restart and run all,
  Stop, Push files / Pull outputs (remote); the idle countdown and **Keep alive** in the last 5 min.
- **Cells**: **one Monaco editor for the focused cell**, the others as highlighted read-only text (Monaco
  per cell is too heavy); markdown cells rendered with the app's `Markdown` and edited on double-click;
  `[n]` counts; Shift+Enter runs and moves on; add / move / delete / change type; queued, running, aborted
  and stale markers.
- **Outputs**: text (ANSI stripped, long output folded), errors with traceback, PNG/JPEG, SVG as a data-URI
  `<img>`, `text/html` in a CSP'd sandboxed iframe (§9b.6). Widgets/JS: "needs JavaScript: open it in
  Jupyter". Markdown attachments and relative images don't show (said once).
- Narrow screens: one column; the toolbar wraps.

## 9b.6 Safety and cost rules (stated and tested)
- **Untrusted output**: HTML goes in `<iframe sandbox="" srcdoc>` whose first element is a CSP meta
  (`default-src 'none'; img-src data:; style-src 'unsafe-inline'`), so no scripts and no network loads;
  size-capped. MIME types from an allowlist, base64 validated, unknown → `text/plain`. Markdown through
  `Markdown` (no raw HTML, no remote images).
- **Paths and input**: notebook paths re-checked on every write (inside, not a symlink); `seq`, `gen`,
  offsets integer-checked; session ids match `nbs-[0-9a-f]{12}` everywhere a path is built; everything
  reaching a shell is `shlex.quote`d.
- **Money**: paid sessions always confirmed; the estimate is the deadline's worst case, reserved in the
  insert transaction (`cost_estimate`) and counted by `committed()` / `month_spent()` with runs; the
  "confirmed total ≥ estimate" and price-slack checks reused; the handle saved before the machine exists;
  `remove_runner` refuses with a live session; the sweep never touches a live session's machine.
- **Every session ends**: Stop, idle, deadline, lost, or found ended at boot.

## 9b.7 Tests and acceptance
- **Unit**: `_pp_kcli` + supervisor with a real ipykernel in the test env (execute, persistence, stream /
  display / error, `!echo` captured, inline PNG, interrupt, restart into a new gen, batch abort, idle exit
  (monotonic), deadline exit, keepalive, caps, `input()` refused); the reader (partial lines, non-ASCII,
  replay from 0 replaces outputs once); nbformat ops, revision counter, external-edit merge, symlink
  refusal; HTML wrapping (CSP present, unknown MIME → text); the cost bound incl. a lost idle pod;
  `orphans(is_live)`; the unique live index.
- **Integration** (fakes): Local end to end (start, run, restart PaperPath mid-cell → reattach, output
  once; kill the supervisor → lost → stale → Restart and run all); SSH over the user-space sshd fixture;
  RunPod with the real `DEADMAN` in `fake_runpod` (kernel survives PaperPath closed; pod ends after the
  kernel's idle end + grace); cap with a live session; `remove_runner` refusal; a boot sweep spares a live
  session. Modal after the spike.
- **Headed**: `scripts/scenarios/m9b.sh` per part (1a: open, edit, add/move cells, outputs rendered safely;
  1b: run, plot, error, interrupt, batch abort, lost + Restart and run all, Keep alive; 2: paid confirm
  against fakes), 390 and 1280 px.
- **Live** (the user runs them): the Modal spike (§9b.4a); one short session each on RunPod and Modal.

## 9b.8 Not in M9b
Widgets and JavaScript outputs; other languages' kernels; several kernels per notebook; collaborative
editing; executing a notebook as a run; syncing remote deletions; extending a deadline; `HF_TOKEN` in
kernels; `%pip` into the shared env.

## 9b.9 Screens to mock before coding
The notebook route (toolbar states incl. unreachable and the Keep alive countdown; one focused editor;
outputs incl. an error, an image, HTML; queued / aborted / stale cells; lost kernel); Start kernel with the
session mode of `PaidConfirmDrawer`; the journal entry; the Runs row.

## 9b.10 Order of work
1. Plan → Fable review → fold in (done).
2. Mock → the user approves.
3. M9b-1a → tests, m9b.sh → commit. 4. M9b-1b → commit. 5. M9b-2a → 2b → 2c, each committed.
6. The user runs the Modal spike → M9b-3 designed and reviewed → built.

## 9b.11 Rename notebooks and files; name a notebook when you make it (2026-12-25)
The user couldn't rename a notebook: `+ Notebook` always makes `untitled.ipynb`, and nothing renames any
experiment file. Mock X9HJn8dNbnyET8Urtgoo2p approved.
- **API.** `POST /experiments/{eid}/file/rename {from, to}` for any listed file, notebooks included (one
  route, one service function `experiments.rename_file`). Both paths pass `safe_rel` with the suffix rule
  of the file's kind; a notebook keeps `.ipynb` (added when missing); a plain file may change suffix only
  to another editable suffix, and a non-editable file (binary, large) keeps its suffix. 409 when `to`
  exists; 404 when `from` doesn't. `runs/`, `outputs/`, `sessions/` refused both ways (SKIP_DIRS).
  Parent folders of `to` are made (≤ 3 deep, as today). `os.rename`, never copy-then-delete.
- **Notebooks.** Refused (409 "Stop its kernel first") while a session on that notebook isn't `ended`.
  Done under the notebook's lock (`nbs.lock` on the old path) so a cell patch can't race it. In one DB
  write: `notebook_sessions.notebook` old → new for that experiment, plus any other row that stores the
  notebook's path (find them all from the code). Publish `notebook.changed` and the experiment change.
- **Create.** `+ Notebook` sends the typed name (`notebooks.create(eid, name)` already takes one).
- **Screen** (as the mock): a pencil per row in the Files list (shown on hover/focus, always on touch),
  inline input, Enter saves, Esc cancels, blur saves; the name before the suffix is selected; error inline.
  The notebook page title gets the same pencil and input; after a rename the page replaces its `?path=`
  (replace, not push) and its query key moves. Pencil disabled with "Stop its kernel first" while live.
  `+ Notebook` opens a name box like `+ New file`; empty name → the box closes. One shared inline-rename
  component for both places.
- **Tests.** Service: rename a file, a notebook (sessions follow), collisions, bad names, the live-kernel
  refusal, SKIP_DIRS, suffix rules. Scenario in `m9b.sh` (or `m9a.sh`): create a named notebook, rename it
  from the list and from its page, the history still shows, a live kernel blocks it.

**Status (2026-12-25): built.** `POST /experiments/{eid}/file/rename {path, name}` (the folder stays fixed,
so `name` is the new last part; the review's simplification). `experiments.plan_rename` validates (listed,
not `FIXED` = requirements.txt / main.py, `safe_rel` on the new name, suffix rule, `check_inside` shared with
`notebooks.path`, collision unless `samefile` for a case-only rename) and `apply_rename` moves last; a
notebook goes through `kernels.rename_notebook` under its lock in one `db.write()` (live check, session
rows, move, `nbs.moved`). Kernel start and notebook delete check inside their write. SSE
`notebook.renamed {path, to}`; the listing adds `renamable` and `kernel_live`. Screen: `NameInput` /
`RenameButton` (components/ui/inline-name.tsx) in the Files list, the notebook title and both + boxes.
Tests: unit `test_rename_files.py`, integration `test_rename_api.py`, vitest `inline-name.test.tsx`,
m9b.sh F0 and section N (58/58 with S F E M O X L K R I A D J W N). The "another tab" check (N9) renames
through the API while the page is open, which is the same SSE path a second tab uses.

## 9b.12 pip inside a kernel says what to do (2026-12-26)
The user ran `!pip3 install opencv-python` in a notebook: the kernel env (uv, no pip) left `pip3` to
`/usr/local/bin`, which installed into the Mac's Python 3.13, so `import cv2` failed with no explanation.
§9b.3 promised `%pip install` → "add it to requirements.txt and restart"; nothing enforced it.
- **Shell pip.** `_pp_kernel.py` (it runs on every target, so one place) writes `<kdir>/bin/` with `pip`,
  `pip3` and `pip3.<minor>` (the kernel Python's), each a tiny `sh` script that prints the message to
  stderr and exits 1, and puts `<kdir>/bin` first on the kernel's `PATH` (before the env's bindir).
  `python -m pip` already fails ("No module named pip") in the env; covered by the same message through
  the magic below when typed as `%pip`.
- **Magics.** `IPYTHONDIR=<kdir>/ipython` with `profile_default/startup/00-paperpath.py` registering line
  magics `%pip` and `%conda` (and their cell forms) that print the message and do nothing.
- **The message** (one constant, shared by both): "pip doesn't install into this notebook. Add the package
  to requirements.txt (one per line), then restart the kernel: PaperPath installs it first, here and on
  remote machines."
- **Not covered, on purpose:** an absolute path (`!/usr/local/bin/pip3 …`) and `subprocess` calls.
- **Tests.** Unit: the shim files, PATH order, the startup file. Integration (local kernel, real
  ipykernel): `!pip install x`, `!pip3 …`, `%pip install x` each print the message, nothing is installed,
  the kernel stays alive; `import numpy` still works. Headed: one m9b check that a `!pip3` cell shows the
  message.

**Status (2026-12-26): built.** As planned with the review log's 8 items:
- `_pp_kernel.py` writes `bin/pip`, `bin/pip3`, `bin/pip3.<minor>` (0755) and `pp_startup.py` once per
  supervisor; `bin/` is first on the kernel's PATH; the startup file goes in through
  `--IPKernelApp.exec_files` (the user's `~/.ipython` is untouched) and wraps `ip.system`/`ip.getoutput`
  (bare `pip`, `pip3`, `pip3.N`, `python[3[.N]] -m pip`) and replaces `%pip` and `%uv`. One sentence
  (`PIP_MSG`) for all of them, "stop the kernel and start it again".
- `kernels.reqs_changed` compares the current requirements' env hash with the live session's `env_hash`;
  the notebook's kernel view carries `reqs_changed`; saving `requirements.txt` publishes `journal.changed`
  (only that file); the bar shows the approved notice and **Stop and start** (stop, then the usual Start
  drawer on the same machine, with the install step and any paid confirmation).
- Also: `PAPERPATH_STATIC_DIR` (`app.static_dir()`) and `make build-frontend-to OUT=…`, so scenario servers
  serve their own build and a test build never replaces the frontend under the running app.
- Tests: `test_kernel_supervisor.py` (pip guards under zsh, shims once/first on PATH/survive restart),
  `test_reqs_changed.py`, `test_kernels_api.py` (the flag, restart keeps it, stop then start hits the
  install gate, the event), `test_security.py` (a separate build served), `ReqsChanged.test.tsx`; m9b
  section G (G1–G8).
- Superseded by §9b.13 (2026-12-26): the refusal and `reqs_changed` were replaced outright by live installs
  and `reqs_delta`.

## 9b.13 Install packages into a running kernel (2026-12-26)
The user: "We need a way to install packages without having to always stop and start my notebook - that's
very inefficient". After §9b.12 every new package costs a Stop, a new env and a Start, and the kernel's
state is lost. This section replaces §9b.12's refusal outright (no back compat):
- `%pip install X` in a cell installs X into the running kernel, and `import X` works in the next cell;
- requirements.txt gets the line, so the next Start builds a proper env;
- the requirements notice gains **Install into this kernel**.

Asking for another version of a package the kernel has already imported installs it and says "restart the
kernel to use it"; Restart keeps what was installed. Removing a package still takes Stop and start, and the
notice says so. Uninstalling isn't offered. Mock approved by the user (`live-install-mock.html`: its tabs are
pip in a cell, Already loaded, Edited requirements.txt, Removed a line, Install fails). Reviewed by Fable,
15 findings, all taken (Review log below).

**What exists today** (read from the code)
- **Envs are content-addressed and shared.** `envs.env_hash` (runners/envs.py:51) hashes the `normalise`d
  requirements, and `envs.install` (envs.py:102) builds `~/.paperpath/envs/<hash>` with `uv venv` + `uv pip
  install --python`. Hosts do the same in `remote.install_env` / `ensure_env` (runners/remote.py:395, 421),
  under `<base>/envs/<hash>`; `volume_sync.python_for` (services/volume_sync.py:493) names that python.
  Modal bakes the list into an image with `Image.uv_pip_install` (runners/modal_client.py:296), which copies
  uv to `/.uv/uv` in the image (modal `_image.py`, `UV_ROOT`). Several sessions and runs share one env, so
  nothing may install into it.
- **The session row has only `env_hash`** (sql/schema/09_journal.sql, notebook_sessions). The packages that
  hash was built from are in `impl_envs.packages_json` (`impl.ensure_env_row`, services/impl.py:245, called
  by `kernels.session_env`, services/kernels.py:114, at every start). `kernels.reqs_changed` (kernels.py:106)
  compares hashes only. It can't tell an addition from a removal, and it knows nothing about packages
  installed later.
- **The supervisor** (runners/_pp_kernel.py):
  - `kernel_env` (:84) builds the kernel's env from an allowlist: PATH = `<kdir>/bin`, the env's bindir,
    system dirs; no `UV_*`, no proxies, no `VIRTUAL_ENV`.
  - `install_guards` (:144) writes the `bin/pip*` shims and `pp_startup.py` once.
  - ipykernel starts with `--IPKernelApp.exec_files` (:175), so the startup file runs at every kernel
    start, Restart included.
  - `_STARTUP_SRC` (:104) wraps `ip.system` / `ip.getoutput` for `pip`, `pip3`, `pip3.N` and `python[3[.N]]
    -m pip`, and replaces `%pip` and `%uv`; all of them print `PIP_MSG` (:41).
  - Restart (`restart`, :405) keeps the kernel folder; Stop ends the supervisor.
- **Kernel folders:**
  - on this Mac: `<experiment>/.paperpath/kernels/<sid>` (`kernels.kdir`, :123), kept after the session ends;
  - on a host: `<base>/kernels/<sid>` (`SshLink.kd`, :167), deleted by `_clear_host` (:1544) through
    `_pp_kcli.remove` (runners/_pp_kcli.py:119), which checks the path strictly;
  - on Modal: a fresh temp folder on the sandbox's own disk (`_pp_mbridge.boot`,
    runners/_pp_mbridge.py:339), gone with the sandbox.

  The files copied in are listed three times (`_spawn` :798, `_start_modal` :892, `_set_up` :922).
- **The kernel can't reach PaperPath.** On hosts and Modal there's no route back; on this Mac the
  LocalhostGuard and the kernel's scrubbed env are deliberate. Everything PaperPath learns from a kernel
  comes through the request and output files (`_pp_kcli`), on every kind, Modal included (`execute` over
  `in`).
  - `Kernels.run` (kernels.py:969) records a request, then writes it.
  - `_apply_outputs` (:1366) rebuilds a request's outputs from its whole out file and writes them into the
    cell (`nbs.set_outputs`).
  - `notebook_requests.cell_id` is NOT NULL (09_journal.sql), and cell ids match `notebooks._CELL_ID`
    (services/notebooks.py:39).
  - The Modal bridge copies only `seq, batch, cell_id, code` from an `execute` (_pp_mbridge.py:150).
  - Finished requests are counted by `_ticks`, by `_end` (the "ran any cell" count and the session journal
    entry) and by the journal list (services/experiments.py:726–727).
- **Outputs are rendered through an allowlist** (`notebooks.render_outputs`, services/notebooks.py:272).
- **requirements.txt** is saved by `PUT /experiments/{eid}/file` (api/journal.py:276), which takes no lock
  and publishes `journal.changed`.
  - The notebook view adds `reqs_changed` (api/journal.py:346), shown by `ReqsChanged`
    (frontend/src/routes/journal/Notebook.tsx:574, used at :409).
  - The Files editor (`FileView`, frontend/src/components/journal/FileView.tsx:58–110) seeds its text once
    and autosaves after 600 ms, so a server-side write to an open file would be lost at the next keystroke.

**What the code ruled out** (checked with uv 0.11.10 and hand-made wheels, offline)
1. **A plain `uv pip install --target <overlay> --python <env python>` ignores the env.** With `ppa==1.0` in
   the env, installing `ppb` (needs `ppa>=1.0`) put `ppa 2.0` *and* `ppb` into the overlay; `--prefix` does
   the same. Dependencies must be resolved against what's installed (step 3 below).
2. **There's no way to forward `%pip` to the server.** Host and Modal kernels can't reach PaperPath, and
   opening a route would undo the localhost model. So the install runs **in the kernel**, on the kernel's
   machine, with the kernel's rights. The server sends installs through the existing request queue and
   reads results from the existing output channel. One install function serves every entry point and every
   kind.
3. **`sys.path` alone isn't enough.** Children (`!python x.py`, `subprocess`, multiprocessing) wouldn't see
   it. **`PYTHONPATH` alone isn't enough either:** it never runs `.pth` files. Both are used (below).
4. **uv isn't on the kernel's PATH, and uv's settings are kept out of the kernel's env.** On this Mac uv
   lives in `~/.local/bin`; a host's is found through `remote._PATH_PREFIX` (remote.py:102); Modal's is
   `/.uv/uv`.
5. **Running uv from `<kdir>` doesn't hide the experiment's `pyproject.toml` / `uv.toml` on this Mac**,
   because the kernel folder sits inside the experiment and uv walks up from its cwd.
6. **`UV_NO_INDEX=1` is ignored by uv 0.11.10**, so tests built on it would reach PyPI.

**Design**
- **One helper, `runners/_pp_pkgs.py`.** It uses the standard library only, is typed and checked by mypy,
  and is importable by the server.
  - It goes into every kernel folder; the three copy lists become one `KERNEL_FILES` constant, used by
    `_spawn`, `_set_up` and `_start_modal`.
  - It defines the two rules both sides use:
    - `REQ`: one strict requirement pattern: a name, optional extras, optional version specifiers; no `@`,
      `;`, `#`, URL or path.
    - `canon(name)`: the PEP 503 canonical name (lowercase; runs of `-`, `_`, `.` become `-`).

    The server imports both for validating results, for `add_requirements` and for `reqs_delta`.
    `envs.name_of`, which doesn't fold `.`, stays only for the env hash.
  - `install(args, *, on_line) -> Result` runs in the kernel process. Its steps:
  1. **Parse** pip-style args.
     - `install` takes `REQ` requirements plus `-q`, `-U/--upgrade` and `--no-save` (ours).
     - `list` and `freeze` print env + overlay.
     - Anything else is refused with one sentence: `uninstall`, `show`, `-e`, `-r`, URLs, paths, index
       flags, `--user`, `-t`. "Removing or changing packages this way needs a fresh kernel: edit
       requirements.txt, then Stop and start."
  2. **What's installed:** `importlib.metadata.distributions()` over the kernel's real `sys.path`, overlay
     included; the first one of each canonical name wins, as imports do.
  3. **Resolve: one `uv pip compile`.**
     - Its input: the requested lines, plus every *other* installed distribution as a `name==version`
       requirement. A requested name loses its own pin, so `numpy==1.26.4` may replace an installed 2.1.3.
       `-U` asks for the newest version of the requested names only.
     - So the resolution can't move anything that wasn't asked for, and it checks that everything already
       installed still fits (dependents included).
     - The new packages are the resolution minus installed (name, version). If none are new, the item is
       `already`.
     - If compile fails, the item is `failed` with uv's message. When the cause is a package already here,
       uv's conflict message names the pair, and the card adds "change requirements.txt, then Stop and
       start".
  4. **Install only the new ones:** `uv pip install --python <sys.executable> --target <overlay> --no-deps
     <name==version …>`. Checked:
     - it adds only those packages;
     - a second run makes no changes;
     - uv takes `<overlay>/.lock` itself;
     - console scripts land in `<overlay>/bin`, with the env's python as their interpreter.

     A version that replaces an env package lives in the overlay and shadows the env copy, because the
     overlay comes first on the path and importlib.metadata reads the same order.
  5. **After:** `importlib.invalidate_caches()` and `site.addsitedir(overlay)`, which runs new `.pth` files.
     Then, for each new distribution, its top-level names from
     `importlib.metadata.packages_distributions()`:
     - a name already in `sys.modules` gives **`restart`**: installed, and a Restart puts it in use. This is
       the mock's "Already loaded" case.
     - a name whose `importlib.util.find_spec` doesn't resolve into the overlay gives **`stop_start`** (for
       example a sub-package of an env regular package): installed but unusable here, so Stop and start.
     - otherwise **`installed`**.
  - **How uv runs:**
    - uv and its settings come from `<kdir>/pkgs.json` (below), never from the kernel's env.
    - uv's env is the kernel's env minus `VIRTUAL_ENV`, plus `pkgs.json`'s allowlisted variables.
    - It runs from a neutral cwd (`/`) with absolute paths, so no project config is read; user-level uv
      config still applies.
    - Both `--python` and `--target` are always passed, so nothing is ever written into the shared env.
  - **Interrupt** (Ctrl-C) stops uv (terminate, then kill) and returns `failed: interrupted`. The overlay is
    listed again, so the result says what actually landed.
  - **The result** goes back as one `display_data` with MIME `application/vnd.paperpath.pip+json`, plus a
    `text/plain` fallback (Jupyter elsewhere shows the sentence). Its shape:
    `{v: 1, save, items: [{req, name, status: installed|restart|stop_start|already|failed|refused, version,
    loaded, message}]}`. uv's own lines stream into the cell as stdout before it.
- **Overlay and kernel env.** The overlay is `<kdir>/overlay` on every kind: on this Mac under the
  experiment's `.paperpath/kernels/<sid>`, on a host under `kernels/<sid>`, on Modal on the sandbox's disk.
  - `kernel_env` adds `PYTHONPATH=<kdir>/overlay` (the folder is made empty in `main()`) and puts
    `<kdir>/overlay/bin` on PATH after `<kdir>/bin`. The kernel and every Python it starts import the same
    packages; children don't get `.pth` effects.
  - `pp_startup.py` calls `site.addsitedir(overlay)` at **every kernel start**, so `.pth` files still run
    after a Restart.
  - The overlay is first on the path, so a requested replacement wins after a Restart.
  - **Restart** (in place) keeps the folder, so the overlay stays.
  - **Stop / end** removes the overlay:
    - On this Mac, `_pp_kcli.remove_overlay(kernels_dir, sid)`, beside `remove`, does it with the same
      checks: a SID-shaped id, a real `kernels` parent, not a link, and the realpath equal to
      `<kernels>/<sid>/overlay`. It then calls `shutil.rmtree` on that literal path, with no shell. `_end`
      and the `boot` sweep (ended sessions' leftovers) call it.
    - Hosts: `_clear_host` already deletes `kernels/<sid>`. Pods and Modal go away.
    - The next Start builds the env from requirements.txt, as today.
- **uv per kind: `pkgs.json`.**
  - **Where the path comes from.** `config.json` gains `uv` and `uv_env`, written where `_config` is
    (kernels.py:787):
    - this Mac: `envs.uv_binary()`, and as `uv_env` only the *extra* part of `envs._uv_env()` (not the
      scrubbed base);
    - SSH / RunPod: `remote.uv_path(t)`, a new function: one `command -v uv` with `_PATH_PREFIX`, called in
      `_set_up` after `ensure_env`, which already needs uv there;
    - Modal: `modal_client.IMAGE_UV = "/.uv/uv"`, with `shutil.which("uv")` as the fallback.
  - **What the supervisor writes.** `install_guards` writes `<kdir>/pkgs.json` on every kind: the uv path,
    the overlay path, and an env. The env is filtered by one allowlist (named `UV_*` settings: index URLs,
    find-links, offline, cache dir, native TLS, index strategy, HTTP timeout; plus `HTTP(S)_PROXY`,
    `NO_PROXY`, `SSL_CERT_FILE`, `XDG_CACHE_HOME`). It's applied to `config.json`'s `uv_env` and to the
    supervisor's own environment, so a host's proxy works. Index credentials are never copied; a private
    index relies on the user's own uv config or keyring.
  - If uv is missing, the item is `failed` ("uv isn't available on this machine").
  - Rejected: adding `uv` to `KERNEL_PINS`. It would rebuild every notebook env once, and it would put a uv
    on the kernel's PATH that a bare `!uv pip install --python …` could aim at the shared env.
- **Entry points** (all call `install`). `_STARTUP_SRC` gets `KDIR` substituted, and:
  - `%pip …` and `%uv pip …` call it.
  - The `ip.system` / `ip.getoutput` wrapper first expands the line as IPython would (`ip.var_expand(cmd,
    depth=1)`), then `shlex`-splits it. An argv that starts with `pip`, `pip3` or `pip3.N`, or with any of
    these followed by `-m pip`, goes to `install`: `python[3[.N]]`, or a path resolving to
    `sys.executable` (`!{sys.executable} -m pip install x`). So does `uv pip`.
  - A line with shell operators (`|`, `&&`, `||`, `;`, `>`, `<`, backticks, `$(`) prints the `%pip`
    sentence instead of being half-parsed.
  - `x = !pip …` returns an `SList` of the output lines; `_exit_code` is set (0, or 1 when anything
    failed or was refused).
  - The PATH shims are the second line, reached only through `%%bash` / `%%sh`, `subprocess` and the like.
    They now print "Use `%pip install <package>` on its own line in a cell" and exit 1. They can't hand a
    result back to PaperPath, so they don't install.
  - `PIP_MSG` and the refusing magics are deleted. The Modal kernel's own `pip` (§9b.12 review item 2) is
    routed too. Absolute paths to other pips and `subprocess` stay uncovered, as before.
- **The notice's install** goes through the same queue as cells.
  - `Kernels.install_added(eid, notebook)` (new) takes the `add` lines that match `REQ`; lines that don't
    are shown as needing Stop and start and never offered.
  - It records a `notebook_requests` row with the reserved `cell_id = "pp:install"` (outside `_CELL_ID`'s
    alphabet, so no cell can have it) and its own batch id, so a Run-all failure doesn't abort it and its
    failure doesn't abort a batch.
  - The requirement list travels as JSON in a new request field `pkgs`, never in code text. Code is never
    built from requirements:
    - `_pp_kcli.encode` validates the field, and the bridge's key list passes it;
    - the supervisor writes `pkgs` to `<kdir>/pkgs-in/<gen>-<seq>.json`, then executes the fixed code
      `import _pp_pkgs; _pp_pkgs.queued(<gen>, <seq>)` (integers only) with `store_history=False`.
  - It waits behind a running cell. A second click while it's still queued **withdraws** it: a new ctl op
    `withdraw` (in `CTL_OPS`, sent like any ctl, Modal included) makes the supervisor abort a queued
    `pp:install` request, and the row ends `aborted`. Once running, it can only be interrupted.
  - Only one at a time; a second request is refused with 409.
- **Install progress lives in `self.installs[sid]`** (state, last uv line, result), not in `self.view`,
  which `_update` and `_unreachable` replace.
  - `kernel_view` and `_publish` merge it in, and `_apply_outputs` routes `pp:install` lines to it, never to
    a cell.
  - It's memory only; after a PaperPath restart it's rebuilt from the open request's out file, which the
    follower reads from 0.
  - `_ticks`, `_end`'s "ran any cell" count, the session journal entry decision and the journal counts
    (services/experiments.py:726–727) all exclude `cell_id = 'pp:install'`. `marks` never sees it.
- **Results, on the server** (`kernels.apply_install`, one function for both entry points). When a request
  finishes, `_apply_outputs` takes the last pip MIME from its lines and treats it as untrusted kernel output:
  - **Validation:** at most 200 items; each `req` must match `REQ` *and* match a requirement the request
    itself carried. That's `pkgs` for the notice; for a cell, a requirement token in the cell's own code.
    Anything else is dropped.
  - **Recording,** in the same DB write as the request's final state: lines with status `installed`,
    `restart` or `already` go into the new `notebook_sessions.overlay_json`, `{canonical name: line}`.
  - **Saving,** if `save` (the default) and the status is `installed`, `restart` or `already`:
    `ex.add_requirements(home, eid, lines)` (new, in services/experiments.py) runs:
    - a line whose canonical name isn't in requirements.txt is appended;
    - a line whose name is there with a different text replaces it (the mock: `numpy==1.26.4` replaces
      `numpy`);
    - comments and order are kept, and `MAX_FILE` is respected.
  - `failed`, `refused` and `stop_start` items change nothing.
  - It then publishes `journal.changed` and `experiment.requirements`.
  - A finished request is no longer open, so a reattach can't apply a result twice. The write is idempotent
    by name. Appended lines are named packages only, and the next Start shows them at the install gate like
    any requirements edit.
- **`reqs_delta` replaces `reqs_changed`.** `kernels.reqs_delta(c, home, eid, s) -> {add, change, remove} |
  None` compares the current `session_reqs` with `impl_envs.packages_json` of the session's `env_hash`, by
  `canon`:
  - `add`: new names;
  - `change`: same name, different line;
  - `remove`: names that are gone.

  A line equal to `overlay_json[name]` is satisfied and drops out of `add` / `change`. So the notice
  disappears after any live install with the line saved, the "Already loaded" replacement included. The
  kernel view's `reqs_changed: bool` becomes `reqs: {add, change, remove, installable} | null`, where
  `installable` is the `REQ`-matching subset of `add`.
- **Paid machines:** no new confirmation. An install is a request, so it counts as activity (idle doesn't
  fire) and runs inside the confirmed deadline.

**States** (as the approved mock)
- **Cell** (`%pip install …`): while running, a spinner line "Installing X into this kernel…"; uv's lines
  stream in. Then one result card (`PipResult`, from the MIME):
  - **installed** (good): "X 4.10.0 is ready in this kernel · added to requirements.txt" ("not saved" with
    `--no-save`). The next cell imports it.
  - **restart** (warn): "numpy 2.1.3 is already loaded in this kernel. Restart the kernel to use 1.26.4;
    what you installed stays". The card has a **Restart** button (the existing restart op). After the
    Restart the card shows "Kernel restarted · numpy 1.26.4 is in use". requirements.txt gets the pinned
    line.
  - **stop_start** (warn): installed, but it can't load in this kernel; Stop and start.
  - **already**: "X 1.2 is already here".
  - **failed** (bad): uv's error in the output, then "Nothing was installed; requirements.txt is unchanged".
  - **refused**: what to do instead.

  On Modal, output comes in steps of seconds, as for any cell.
- **Kernel bar notice** (`ReqsChanged`, `data-testid=nb-reqs-changed`):
  - **new packages** (info): "`requirements.txt` has N new package(s): names", with **Install into this
    kernel** and **Stop and start**.
  - **installing**: a spinner and "Installing names into this kernel…", with only the disabled Install
    button. While waiting behind a running cell it says so, and clicking Install again withdraws.
  - **installed** (good): "✓ names is installed in this kernel", with **Dismiss**. The delta is empty, so
    the notice goes once dismissed or when the view next reloads.
  - **removed / changed / not installable** (warn): "`requirements.txt` no longer lists X. Removing a
    package needs a fresh kernel" (or the changed or non-installable lines), with **Stop and start** only.
    A mix shows Install for the installable additions too.
  - **failed**: the reason and **Try again**; Stop and start stays.
  - **offline / remote error**: the host can't be reached (502 from the endpoint, or the bar's existing
    unreachable state), or the index can't be reached (failed, with uv's sentence). A kernel that ends
    mid-install takes the notice with it.

**Data / API / events**
- Migration `0025_kernel_overlay.sql`: `ALTER TABLE notebook_sessions ADD COLUMN overlay_json TEXT`. The
  schema file and models are regenerated.
- `POST /experiments/{eid}/notebook/kernel/install?path=` → `{queued: [lines]}`, or `{withdrawn: true}`
  when one was queued.
  - 409: no live kernel, still starting, nothing installable, already running.
  - 502: can't reach the kernel.
- Kernel view: `reqs` (above), and `install: {state: waiting|installing|done, line, result} | null` from
  `self.installs`.
- Notebook view: `render_outputs` allows the pip MIME, validated, as output kind `pip`.
- Request: optional `pkgs: [lines]` (`_pp_kcli.encode`, the bridge's key list, the supervisor). Ctl op
  `withdraw`.
- SSE (frontend/src/lib/sse.ts): **`experiment.requirements`** `{experiment_id, added: [lines]}`.
  - `FileView` with requirements.txt open follows one rule: append any added line whose canonical name is
    missing from the editor's text, and save if the text changed. A pending edit is kept, and the server's
    line is never lost.
  - `PUT /file` stays lock-free, as today.
  - `notebook.kernel` carries install progress, and `journal.changed` is still published.

**Tests** (behaviour, not strings; never the network; skip when uv is missing, as test_impl_api.py does)
- **Fixture:** tiny wheels built by hand with `zipfile`, under names that can't exist on PyPI:
  - `ppzq-base 1.0` and `2.0`;
  - `ppzq-dep` (needs `ppzq-base>=1`) and `ppzq-new` (needs `ppzq-base>=2`);
  - `ppzq-tool` (a console script);
  - `ppzq-sub` (installs into a sub-package of an env regular package, for `stop_start`).

  uv runs with `UV_OFFLINE=1`, a fresh `UV_CACHE_DIR` and `UV_FIND_LINKS=<wheels>`, through `pkgs.json`.
  The env is a `uv venv` with `ppzq-base==1.0`, made offline from the same folder.
- **Unit `test_pp_pkgs.py`:**
  - `ppzq-dep` adds only itself to the overlay and imports;
  - `ppzq-base==2.0` installs into the overlay: `restart` when `ppzq_base` is imported, `installed`
    otherwise, and a fresh interpreter with the overlay first sees 2.0;
  - `ppzq-new` (needs a newer dependency that wasn't asked for) is `failed`, with the overlay unchanged;
  - `ppzq-base` is `already`;
  - an unknown name is `failed`, with the overlay unchanged;
  - uninstall, show, `-e`, a URL, `-r` and `name @ url` are refused;
  - `ppzq-tool`'s script runs from `overlay/bin`;
  - `ppzq-sub` is `stop_start`;
  - Ctrl-C leaves an honest listing;
  - an experiment-style `uv.toml` above the kernel folder is not read;
  - the shared env's file list is identical before and after every case.
- **`test_kernel_supervisor.py`** (real ipykernel, `SHELL=/bin/zsh`) replaces the pip-guard tests:
  - each spelling installs and emits the MIME: `%pip install`, `!pip3 install`, `!python -m pip install`,
    `!{sys.executable} -m pip install`, `%uv pip install`, `x = !pip install` (an SList, `_exit_code`);
  - `!pip install x && echo` gets the sentence;
  - `import ppzq_dep` works in the next request, same gen, and in a child `python -c`;
  - after Restart it still imports, and a `.pth` in the overlay ran;
  - a `pkgs` request runs `queued`, and `withdraw` aborts a queued one;
  - the shims print the `%pip` sentence.
- **`test_reqs_delta.py`** (replaces `test_reqs_changed.py`): add / change / remove, `canon` folding (`a.b`
  = `a-b`), satisfaction by `overlay_json`, `installable` excluding non-`REQ` lines.
- **`test_kernels_api.py`:**
  - a cell install appends to requirements.txt (not with `--no-save`, not on `failed`);
  - a pinned replacement replaces the line;
  - events are published;
  - payload items the request didn't carry are dropped;
  - the notice delta empties after a cell install and after the endpoint;
  - the endpoint's request never touches a cell, the execution count, `_ticks`, the journal counts or the
    session entry;
  - second click withdraws; 409s;
  - install state survives `_update` / `_unreachable`;
  - Stop removes only `<kdir>/overlay`;
  - the next Start's env includes the line through the install gate.
- **`test_kernel_links.py` / unit:** `remove_overlay` refuses a planted symlink (overlay → elsewhere), a
  non-SID id and a fake `kernels` parent, and removes only the overlay.
- **`test_add_requirements`** (unit): append, replace by canonical name, comments kept, idempotent, size
  cap, non-`REQ` lines refused.
- **`test_kernels_ssh.py`:** one cell install on the test sshd (uv env through the sshd's `SetEnv`), with the
  overlay under `kernels/<sid>` and cleared by `_clear_host`.
- **`test_kernels_modal.py`:** one install over `in` on FakeModal, with `IMAGE_UV` falling back to the local
  uv.
- **vitest:**
  - `ReqsChanged.test.tsx`: each notice state, Install only for `installable`, only the disabled button
    while installing, Dismiss;
  - `PipResult.test.tsx`: each card, and Restart calling the restart op;
  - `FileView.test.tsx`: `experiment.requirements` with and without a pending edit.
- **m9b.sh:** section G's G2 (the refusal) is replaced. A new **section T** runs after G, with its server
  started with `UV_OFFLINE=1`, a fresh `UV_CACHE_DIR` and `UV_FIND_LINKS=$WORK/wheels` (the script builds
  the wheels). The checks follow the mock's tabs:
  - T1: start.
  - T2: a `%pip install ppzq-dep` cell shows the spinner and then installed; the next cell imports it with
    the kernel gen unchanged.
  - T3: the open Files editor shows the line, and a keystroke doesn't lose it.
  - T4: no notice.
  - T5: saving `ppzq-tool` into requirements.txt shows the notice with Install; installing shows only the
    disabled button; then the good callout and Dismiss; `!ppzq-tool` runs.
  - T6: after importing `ppzq_base`, a `%pip install ppzq-base==2.0` cell shows the restart card. Its
    Restart button gives 2.0 in use, and requirements.txt has the pinned line.
  - T7: deleting a line shows the warn notice with Stop and start only.
  - T8: a misspelt name shows failed, with requirements.txt unchanged.
  - T9: Stop, and `<kdir>/overlay` is gone.
  - Shots at 390 and 1280.

  H, P and Q get one cell-install check each, with the host's uv pointed at the same wheel folder (the test
  sshd's `SetEnv`, FakeModal's environment, both with `UV_OFFLINE=1`).
- **Live check for the user to run:** one `%pip install` in a real Modal session. It confirms `/.uv/uv` is in
  the session image and the sandbox reaches PyPI.

**Not in scope**
- Uninstall, and removing packages live.
- A replacement that breaks an installed dependent: compile fails, and the fix is Stop and start.
- Installs from URLs, paths, `-e`, `-r` or custom index flags.
- `pip` reached through `subprocess`, an absolute path, or `%%bash`.
- Making the shared envs read-only on disk.
- Runs (`impl_runs`) using an overlay: they build from requirements.txt, which already has the line.
- `%conda`.

**Status (2026-12-26): built.** As planned (§9b.13 and its review log), with these deviations:
- **Resolution.** The plan pinned every installed dist as a requirement. uv then needs every one of them
  findable, which fails offline with the project venv's ~200 dists. Instead, the requested lines and the
  installed dependents of the requested names go in as pinned requirements. Every other installed dist is a
  constraint (`-c`), which uv only consults when the package enters the graph. The installed versions of
  the requested names are written as preferences into the `-o` file, so a bare `ppzq-base` stays
  "already". `-U` adds `--upgrade-package`. The result is the same: nothing that isn't asked for moves, and
  a clash fails with the sentence. Checked offline with uv 0.11.10.
- **Line equality.** Lines are compared with `_pp_pkgs.same()` (canonical name plus the normalised rest), so
  `Pillow` vs `pillow` and `ruamel_yaml` vs `ruamel.yaml` are no change. This applies in
  `add_requirements` and `reqs_delta`.
- **The cell's output.** A cell's install first emits a "running" pip output `{v:1, state:"running", reqs}`
  (the spinner), then the result. Only the last pip output of a cell is kept. Cells carry `gen` in the view,
  so "Kernel restarted · X v is in use" shows once `kernel.gen > cell.gen`.
- **Notice installs after a restart.** The lines a notice install carried are saved in
  `<kdir>/pp-installs/<gen>-<seq>.json`, so a server restart can still check that install's result. This is
  in addition to the memory-only `installs`.
- **The open editor.** With nothing unsaved, an open requirements.txt reloads on `experiment.requirements`.
  With an edit pending, the added lines are appended to it and it's saved.
- **UI.**
  - While waiting behind a running cell, the notice's button reads **Cancel install**; pressing it withdraws
    the install.
  - The info tone stays the design system's grey rather than the mock's accent-weak.
  - `Callout` gains `good`.
- **Test plumbing.**
  - FakeModal passes the server's allowed uv settings (`uv_env_from`) to the sandbox.
  - The test sshd takes `SetEnv` pairs (`sshd.py start <dir> [port] [K=V …]`).
  - The fixture CLI builds the wheels (`python -m tests.backend.fixtures.ppzq_wheels <dir>`).
- **m9b scenario.**
  - G2 checks `!pip3 uninstall` being refused in the cell, and G4 checks the "fresh" (warn) notice.
  - T6 installs `ppzq-base==1.0` over the loaded 2.0 (`ppzq-dep` brought 2.0, so `==2.0` would be
    "already").
  - T3 also checks a line arriving while the editor is open.
  - H, P and Q use `%pip install --no-save ppzq-dep`, so requirements.txt stays as later steps expect.
  - Section T has a setup step `Tw` that builds the wheels before T's server starts.

Tests:
- Backend: 1517 passed (full suite), perf 57 passed. ruff and mypy are clean.
- New or changed backend tests: `test_pp_pkgs.py` (19), `test_kernel_supervisor.py` (every pip spelling
  under zsh, notice install and withdraw, shims), `test_kcli_remove.py` (`remove_overlay`),
  `test_reqs_delta.py` (renamed from `test_reqs_changed.py`), and `test_kernels_api.py`,
  `test_kernels_ssh.py` and `test_kernels_modal.py` (one install each, offline from the ppzq wheels).
- vitest: 201 passed, including the new `PipResult.test.tsx`, the rewritten `ReqsChanged.test.tsx` and the
  `experiment.requirements` cases in `FileView.test.tsx`.
- Headed scenario runs:
  - m9b 132/132, all sections: S F E M O X L K R I A D J G Tw T W N H P Q. T's server ran with
    `UV_OFFLINE=1`, a fresh cache and the wheels only. H, P and Q ran with uv offline at the wheel folder.
  - m9a 60/60 and m9c 65/65 (the workspace editor changed).

Live check left to the user: one `%pip install` in a real Modal session (it confirms `/.uv/uv` is in the
session image and the sandbox reaches PyPI).

**Review log** (§R… Fable, 2026-12-26, §9b.13, read-only against the code and uv 0.11.10; 15 findings, all
taken)
1. The plan contradicted the mock's "Already loaded" tab → a requested name loses its own pin and installs
   into the overlay; if its import is already loaded the card says restart to use it (Restart button), and
   the pinned line replaces the requirements line; `reqs_delta` needs no special case.
2. `UV_NO_INDEX=1` is ignored by uv 0.11.10 → `UV_OFFLINE=1`, a fresh `UV_CACHE_DIR` and `UV_FIND_LINKS`
   everywhere in tests (sshd, FakeModal, section T); wheel names that can't exist on PyPI.
3. `cwd=<kdir>` still finds the experiment's uv config (uv walks up) → uv runs from `/` with absolute paths.
4. `PYTHONPATH` never runs `.pth`, and an `addsitedir` only after installs is lost at Restart →
   `pp_startup.py` calls `site.addsitedir(overlay)` at every kernel start; children don't get `.pth` effects
   (said).
5. The collision check was the wrong question → after an install, `packages_distributions()` names: in
   `sys.modules` → `restart`; `find_spec` not into the overlay → `stop_start`; the "shadows" note dropped.
6. Gaps in the `!pip` routing → `var_expand` first, match an argv resolving to `sys.executable`, refuse
   lines with shell operators, `x = !pip` returns an SList and sets `_exit_code`; `%%bash` reaches only the
   shim (said).
7. `pp-install` matches `_CELL_ID` and could collide → `pp:install`.
8. `self.view[sid]` is replaced by `_update` / `_unreachable` → `self.installs[sid]`, merged into
   `kernel_view` and `_publish`, rebuilt from the open request after a restart.
9. More places count requests → `_ticks`, `_end`'s count and journal entry, and experiments.py:726–727 skip
   `pp:install`; it has its own batch id; a second click withdraws a queued install (ctl `withdraw`).
10. `envs.normalise` isn't strict enough to trust → one `REQ` pattern and one `canon` in `_pp_pkgs.py`,
    imported by the server; results accepted only for requirements the request carried.
11. The notice could offer lines the helper refuses, and building code from requirements is unsafe → only
    `REQ` lines are installable (others shown as Stop and start); the list travels as JSON (`pkgs`), with
    fixed code.
12. uv settings were loosely defined → only `_uv_env()`'s extra part, `pkgs.json` written by
    `install_guards` on every kind, an allowlist of `UV_*` variables, Modal `/.uv/uv` with a
    `shutil.which` fallback, and one live Modal check listed for the user.
13. Removing the overlay on this Mac needs the `kcli.remove` checks → `remove_overlay` beside it (SID,
    real `kernels` parent, no link, exact realpath, `shutil.rmtree` on the literal path); tested with a
    planted symlink.
14. Overbuilt → no third uv call (uv's conflict message names the pair), no fallback for a missing
    `impl_envs` row, `overlay_json` is `{canonical name: line}`, no `pip show`, `distributions()` on the
    real `sys.path`, first wins.
15. The FileView merge and the notice's look → one rule (append missing names, save if changed); `PUT
    /file` stays lock-free; after an install the notice is a green callout with Dismiss, and while
    installing shows only the disabled Install button (as the mock).

## §R Review log
Fable, 2026-12-19, read-only against the code. 20 findings; all accepted.
1. `orphans(is_live)` never built; the sweep would end live sessions' machines → M9b-2a builds it, tags
   sessions, reattaches before the sweep (§9b.4).
2. Backends are tied to `impl_runs` / run ids → lease refactor in M9b-2a; `nbs-` ids accepted by
   validators; outputs to `sessions/<id>/` (§9b.0, §9b.3).
3. RunPod dead-man would kill a kernel 15 min after PaperPath closes → dead-man counts supervisors (§9b.4).
4. Cap, spend and runner removal ignore sessions; per-run budget unaddressed → `cost_estimate`,
   `budget_cap`, unions, RESTRICT, deadline ≤ budget ÷ price (§9b.3, §9b.6).
5. Modal `exec` hung in M9a's live run and has no `stdin=` → M9b-3 gated on the user's spike; streaming,
   single-flight (§9b.4).
6. Restart vs Modal's main process; SIGINT to a group unsafe → supervisor with the kernel as a child; ctl
   files; gens (§9b.2).
7. Duplicates/loss across two stores; mid-line offsets → requests table, replay-and-replace, bytes to last
   newline, `ensure_ascii` (§9b.2).
8. mtime revision clashes with output writes; `EDITABLE` bypasses the lock → own endpoints, cell ops,
   counter, external-edit merge (§9b.1).
9. Queue semantics → batches with abort (§9b.2).
10. Custom InteractiveShell misses fd output, inline plots, `input()`, `\r`, caps → **ipykernel** behind the
    supervisor (§9b.2).
11. Wall-clock idle after sleep; idle open notebook dies → monotonic on Local, Keep alive, countdown.
12. Lost pods over-billed; Modal timeout past what was confirmed → last_seen bound; timeout = deadline
    (§9b.4).
13. ipython in `normalise` re-hashes everything; cleanup deletes live venvs → session-only list; protect
    hashes; install gate (§9b.3).
14. Runs/sessions rule incoherent; busy_key; remove; shutdown → independent; listed fixes (§9b.3).
15. Migration: unique partial index, ON DELETE, `journal_entries.session_id`, `KINDS` (§9b.3).
16. `sandbox=""` doesn't block network loads → CSP in `srcdoc`, MIME allowlist (§9b.6).
17. Symlinks, integer checks, request cap everywhere, env allowlist (§9b.6, §9b.2).
18. Polling cost; two transports → one `_pp_kcli`, one ssh call per poll, back-off (§9b.4).
19. Split too coarse → 1a / 1b / 2a / 2b / 2c / 3.
20. Monaco not CodeMirror; 340 px pane; one paid drawer; `/runs` union → full-width route, one focused
    editor, `PaidConfirmDrawer` session mode, union (§9b.5, §9b.3).

Fable, 2026-12-21 (§R2, the Modal transport without `exec`), read-only against the code and modal 1.7.1.
12 findings; all taken.
1. Container credentials are ambient; kernel code gets them too → credential rule + Q0 probe; A uses none.
2. V1 main-process stdio goes through the API and needs no credentials → candidate A, preferred; spike S0.
3. `client.stub.QueueGet` is async and internal → own call path on Modal's loop, hand-parsed bytes frame.
4. The reader re-reads from 0, not by offset → Mac-side mirror, replay from the mirror's size.
5. A lost last chunk is never noticed → `state` carries out sizes; replay when short; `retry=None`.
6. `in` not loss- or duplicate-safe; ctl named by `time_ns` → ids, de-dup, acks, resend.
7. State heartbeats behind a full `out` backlog; one bridge thread → separate state, two threads.
8. Kernel code can forge out items → Mac-side caps; billing/ended only from `Sandbox.poll`.
9. Push / Pull / Stop's pull have no path without exec → over `in`, Volume commit + API read, bounded wait.
10. `modal` in the kernel's env → own `--target` dir (B only).
11. Spike gaps (rate limits, resume, sleep) → S0 / Q measurements.
12. Queue lifecycle details → B's lifecycle bullet.

Fable, 2026-12-21 (§R3, the decided Modal design), read-only against the code and modal 1.7.1. 13
findings; all taken (see "Changes from Fable §R3" in §9b.4a): stdin index per handle (F5), outbox with
ordered ids, gen of executes, parts as byte ranges written by rename and numbered (no listdir, slower
cadence), bounded reads, `sandbox_v2` set once + dual listing (F6), `remove` of `sessions/` (and the
uncaught `RemoteError`), readiness (F7), zero-padded ctl names, commit scope (F8), half-written parts (F9).

Fable, 2026-12-25, §9b.11 (rename), read-only against the code. 11 findings; all taken, plus both
"overbuilt" notes:
1. Files-card autosave (600 ms timer on the old path) would recreate the old file → flush/await the
   pending write before renaming, move the file query cache, reset `file` when it leaves `e.files`.
2. Notebook page `send` closes over `path` → rename runs through `chain` after `await send(flush())`,
   seeds `nbKey(new)`, then replaces `?path=`.
3. Other tabs ignore `notebook.changed` without a rev bump → new SSE `notebook.renamed {path, to}` in
   lib/sse.ts; an open page on the old path replaces its `?path=`.
4. Kernel start checks `is_file()` outside its write and ignores `nbs.lock` → live check, `os.rename` and
   the UPDATE in one `rt.db.write()` (rename last); `start` moves its existence check inside its write
   block; `delete_notebook` gets the same treatment.
5. Circular import → the service function is sync and takes `c`; the route takes `nbs.lock`.
6. `from` validated by membership in the listing, not `safe_rel`; `safe_rel` on `to` only; the pencil is
   hidden where a rename can't be done.
7. Exists check inside the lock; case-only rename allowed when `samefile`; `nbs.path` for notebook ends
   and `write_file`'s resolve check for plain files (symlink guard).
8. `_written` moves old → new; the old `_locks` entry is dropped.
9. A just-stopped follower holding the old name: confirm its 404 is harmless once the session is ended.
10. `requirements.txt` and `main.py` can't be renamed (PaperPath uses those names; no pencil); the
    experiment query is invalidated after every rename.
11. Ended sessions already at the `to` name (a deleted notebook's history) merge with the renamed one's:
    accepted, said here.
Overbuilt, taken: the folder stays fixed (rename only the last part; no mkdir); suffix rule simplified to
"notebooks keep `.ipynb`; others may change only to an editable suffix, else keep their own".

Fable, 2026-12-26, §9b.12 (pip in a kernel), read-only. 7 findings; all taken:
1. Restart is in place (same env); nothing reinstalls or notices a changed requirements.txt, and the
   §9b.3 "restart to use it" notice was never built → the message says "stop the kernel and start it
   again"; the kernel-bar notice is added to this section (pending the user's word on it).
2. Modal's kernel Python has pip (debian_slim + uv_pip_install), so `!pip install` works there today and is
   lost with the sandbox → Modal is blocked on purpose, said here; `python -m pip` isn't caught there.
3. `!` runs `$SHELL -c`, and zsh sources `~/.zshenv` (it can prepend to PATH) → the startup file also
   wraps `ip.system`/`getoutput` to catch a leading `pip`, `pip3`, `pip3.N`; PATH shims stay as the second
   line; the integration test runs under `SHELL=/bin/zsh`.
4. Missed spellings → `%uv` overridden too; the system wrapper also catches `python -m pip` / `python3 -m
   pip`; other absolute or minor-specific pips not on our PATH listed as not covered.
5. `IPYTHONDIR` drops the user's `~/.ipython` and scatters history → keep the default dir; pass the
   startup file with `extra_arguments=["--IPKernelApp.exec_files=<kdir>/pp_startup.py"]`.
6. Overbuilt → no cell forms (`%pip` has none); `%conda` left alone (it already refuses outside conda).
7. Shims written once in `main()` before `start_kernel()`, mode 0755, the minor from `sys.version_info`.
8. (The user, 2026-12-26, wording approved) **The kernel-bar notice.** While a session is live and the
   env hash of the current requirements.txt (the same normalise + notebook pins used at start) differs
   from the session's `env_hash`, the kernel view carries `reqs_changed: true` and the kernel bar shows
   "requirements.txt changed since this kernel started. Stop and start the kernel to install it." with a
   **Stop and start** button: stop, then the existing start path on the same machine (through the install
   gate and, for paid machines, the existing confirmation), never skipping either. Recomputed on
   `journal.changed` for the experiment's files.

Fable, 2026-12-26, §9b.13 (live installs), read-only against the code and uv 0.11.10. 15 findings; all taken
(listed in §9b.13's Review log).
