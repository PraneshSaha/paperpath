# M9a: runner interface, research journal, Modal

Part of the M7–M10 plan (docs/phases/M7.md). The user's requests this phase answers:
- "Support Modal as a compute resource."
- "Per-paper experiments folders (one can span several papers) … and result notes: a running research
  journal that cuts across papers, to look back on." Notebooks are M9b; agents are M10.

Process: reviewed by Fable before any code (§R, all findings taken); every screen is an interactive mock
the user approves first (§9.8).

**Split** (Fable 34): three parts, each committed and tested before the next.
- **M9a-1**: the runner interface, the per-provider ledger, the cost fix, the `impl_runs` rebuild. No new UI.
- **M9a-2**: experiments and the journal, on Local and SSH. The user-visible value; needs no Modal, and
  proves the owner-neutral interface before Modal is built on it.
- **M9a-3**: Modal, for exercises and experiments, gated by a live smoke test the user runs.

## 9.0 What exists today (read from the code)
- **Dispatch**: `impl.Manager.start_run` (`services/impl.py:889`; the local/remote branch at `:915`, the
  RunPod-only confirmation gate at `:905`). Local runs in `Manager._run` through a pipe
  (`runners/proc.py:95`), is killed at shutdown (`impl.py:1028`) and swept at boot (`impl.py:1040`).
  Remote runs go to `remote_runs.Remote.run` (`services/remote_runs.py:375`), which branches on
  `ssh` / `runpod` in `run`, `_setup`, `follow`, `_end`, `_teardown`, `reattach`; RunPod is also
  hard-coded at `:66`, `:136`, `:177`, `:456`, `:581`, `:594`, `:611`, `:691`.
- **Tied to exercises**: runs read an exercise level (`impl._ctx`, tests, dataset spec, env hash), write
  `impl_runs` (`workspace_id` NOT NULL), key tasks and `busy()` by workspace (`impl.py:874`, `:916`), award
  points in `_end` (`remote_runs.py:689`); `reattach` (`:747`) and `/runs` (`api/runners.py:157`)
  inner-join through workspaces, levels and path nodes; the Runs page links every row to a path node.
- **Detached remote runs**: a wrapper (`runners/remote.py:30-95`) runs the command, writes `log.txt`,
  `state.json`, `report.json`; it keeps going when PaperPath closes and is reattached at the next start;
  RunPod adds the dead-man (`runpod.py:40-100`), teardown, and `sweep_orphans` by pod name.
- **Money**: `spend_ledger(month, runpod_usd, cap_usd)`; the enforced cap is `runners.config_json.
  monthly_cap` (`cap_usd` is written, never read). `_teardown` charges price × (now − start)
  (`remote_runs.py:719`): a run reattached days after its pod died is charged for the days.
- **Modal SDK facts** (from the `modal==1.6.4` wheel source, the latest stable on PyPI 2026-12-18):
  - `Client.from_credentials(token_id, token_secret)`; `Client.hello()` verifies a token.
  - `Sandbox.create(*cmd, app=, name=, tags=, image=, gpu=, cpu=, memory=, timeout=, idle_timeout=,
    volumes=, workdir=, client=)`; `timeout` default 300 s, at most 24 h. Tags are set atomically at
    creation. `Sandbox.list(app_id=, tags=, client=)` filters by tags; `Sandbox.from_id`;
    `Sandbox.from_name` needs a deployed app (not used). `sb.poll()`, `sb.terminate()`, `sb.exec()`.
  - When a sandbox's main process exits, the sandbox ends and its filesystem with it.
  - Volumes: `Volume.from_name(..., create_if_missing=True)`, `batch_upload` (before any sandbox),
    `listdir`, `read_file` (after the sandbox has ended); writes inside a sandbox are committed every few
    seconds and at termination.
  - `Image.debian_slim(...).pip_install(...)`, `Image.add_local_dir`; builds are cached by content.
  - No pricing API: per-second rates are a dated table (§9.6).

## 9.1 M9a-1: the runner interface (refactor; no behaviour change)
- **`runners/base.py`**:
  - `Owner`: `level(level_id, workspace_id)` or `experiment(experiment_id)`. Hooks per owner:
    `busy_key` (`level:<ws>` / `exp:<id>`), `on_finish(run, status)` (level → award points;
    experiment → link the run to its journal, M9a-2), and the event to publish.
  - `RunSpec`: run id, owner, the run directory's source (a snapshot function, §9.2), the command with
    `{python}` and `{run}` placeholders (Fable 9), env, requirements (hash + packages), timeout, an
    optional dataset spec, whether the pytest plugin is injected.
  - `Backend`, one per kind (`local`, `ssh`, `runpod`, later `modal`):
    - `detached: bool` (local: no; ssh, runpod, modal: yes). Closing PaperPath leaves detached runs live;
      local runs are killed and swept at boot, as today (Fable 8).
    - `estimate(spec, choice) -> Estimate | None`; None means free. **The confirmation gate becomes
      "estimate is not None and no confirmed total ≥ the recomputed one"** (Fable 6); tested per backend.
    - `prepare(spec, log)`: anything before a remote machine exists (Modal: the image build, §9.4).
    - `acquire(run, spec, est, log) -> Session`; `install(session, spec, log)` (env on the target);
      `push(session, run_dir)`; `start(session)`. A backend may push before acquire (Modal); the driver
      calls the steps in the order the backend declares (Fable 2).
    - `python(session)`, `device(session)` (Fable 9).
    - `poll(session) -> Poll` (state, new log lines, provider end time if known); `sync(session)`
      (TensorBoard every 30 s, Fable 10); `pull(session, run_dir, cap)`; `stop(session)` (signal, wait for
      state, then pull; terminate only as the fallback, Fable 18); `release(session)`.
    - `reattach(ref) -> Session | None`; `orphans(is_live) -> list[ref]`, where `is_live` is a function, so
      M9b sessions can own machines without a run (Fable 32).
    - Acquire/release without `start` is allowed (M9b notebook sessions).
  - **One driver, `Runs`**: prepare → acquire → install → push → start → follow (poll, sync, deadline,
    live cost) → pull → `finish(run, status)` → release. **Every exit goes through `finish`**: success,
    failure during setup, stop, boot-time interruption, reattach failure (Fable 11). `finish` calls the
    owner's hook.
- **Compatibility** (Fable 7): `Manager.remote` stays as a facade (`reattach`, `sweep_orphans`, `stop`),
  as do `Manager.closing` and the `ws:<id>` task key for levels. Existing tests pass unchanged except
  the lines named here, if any turn out to be needed: `tests/backend/integration/test_remote_runs.py:132-138`.
- **Call sites moved to the owner** (Fable 5): `remote_runs.py:747` and `api/runners.py:157` become LEFT
  JOINs; `impl.py:874`, `:916` key by owner; `remote_runs.py:689` → `finish`; `RUN_COLS` (`impl.py:544`);
  `frontend/src/routes/runs/Runs.tsx:53` links by owner.
- **Local** keeps its pipe in `Manager._run`; `LocalBackend` only declares `detached = False, paid = False`.
  Validation (`run_pytest`, `val-` ids) and exercise test runs share `run_pytest` and the `PYTEST` command
  (one function per step).
- **Cost to when billing stopped** (Fable 16): cost = rate × (min(now, deadline, provider end time,
  start + the wrapper's reported seconds + setup) − start), in the driver, for RunPod now and Modal later.
  Test: "PaperPath closed for longer than the deadline" charges at most the deadline.
- **`impl_runs` rebuild** (Fable 4, 13), in `0011_runs_owner.sql`: `workspace_id` becomes nullable, **no
  CHECK** (an owner is enforced in code). `experiment_id` is added by M9a-2's migration with
  `ALTER TABLE … ADD COLUMN experiment_id REFERENCES experiments(id) ON DELETE SET NULL` (SQLite allows an
  FK column added with a NULL default), so there's no second rebuild; experiments are soft-deleted, so the
  FK never fires.
  - Explicit column lists, `INSERT … SELECT … ORDER BY rowid`, all four existing indexes recreated
    (including the partial `ix_impl_runs_live`), inside the migration transaction; nothing references
    `impl_runs` today, so the DROP is safe.
  - Also: `tests/perf/generate.py:624`, `tests/perf/registry.py:336`, the `kind` comment, the `runners`
    comment (`sql/schema/06_impl.sql:65`).
- **Ledger per provider** (Fable 14, 15): `spend(month, provider, usd, PRIMARY KEY (month, provider))`,
  copied from `runpod_usd`; `cap_usd` dropped (caps stay in runner config). `month_spent(c, provider)` and
  `add_spend(c, provider, usd)`; the live sum filters by the provider's runner. Readers updated:
  `remote_runs.py:205, 244, 250-260, 288`, `api/runners.py:170`, `Runs.tsx:29`, `schema_dump.py:66`,
  `models.py`, `test_remote_runs.py:223`. `/runs` returns `spent: {provider: usd}` and keeps `month_spent`
  (RunPod) for the existing test.
- **Tests**: the existing local, SSH, RunPod and reattach suites; a driver test for both modes (detached
  and not); the confirmation gate per backend; the cost-cap test above; the migration keeps every row,
  order and index.

## 9.2 M9a-2: experiments and the journal (Local and SSH)
- **Terms** (Fable 32): a bank item of kind `experiment` is an **experiment idea**; a row in
  `experiments` is an **experiment**.
- **Tables** (`0012_journal.sql`, domain `09_journal`):
  - `experiments(id, title, hypothesis, status, command, timeout_s, runner_id → runners ON DELETE SET
    NULL, created_at, updated_at, deleted_at)`. No CHECK on `status` (`planned | running | done |
    dropped` in code). The folder is derived from the id (validated like `workspace_dir`), not stored
    (Fable 24).
  - `experiment_papers(experiment_id, paper_id)`, `experiment_items(experiment_id, item_id)`.
  - `journal_entries(id, experiment_id NULL, paper_id NULL, kind, body_md, run_id NULL → impl_runs ON
    DELETE SET NULL, created_at, updated_at)`; indexes `(experiment_id, created_at)`, `(created_at)`; no
    CHECK on `kind` (M10 adds agent entries). A `run` entry stores only `run_id` and the learner's note;
    runner, time, cost, status and the log tail are read live from `impl_runs` and the run log (Fable 31).
  - Every FK with a leading index and an ON DELETE clause.
- **The folder**: `~/.paperpath/experiments/<id>/`, made with `main.py` and `requirements.txt`.
  - The editor opens text files (`.py .txt .md .json .yaml .toml .cfg .sh .csv`, ≤ 1 MB; `.ipynb` added in
    M9b). Other files are listed, not opened.
  - **Snapshot for a run** (Fable 12): the tree minus `runs/`, `outputs/`, dot-directories and
    `__pycache__`, at most 50 MB in total (refused with a sentence otherwise), into the run directory; no
    pytest plugin. The snapshot (code, `requirements.txt`, command) is kept under `runs/<run id>/code/`,
    so a result can always show what produced it (Fable 29).
  - **Outputs**: files the run writes to `outputs/` come back into `runs/<run id>/outputs/`, at most
    200 MB; larger files are listed as left on the runner. Pull order: report → outputs → TensorBoard.
  - "Open folder": a server-side `open <dir>` on the path derived from the validated id; macOS only;
    never a client-supplied path (Fable 33).
  - Removing an experiment soft-deletes it, refuses while a run is live, and moves the folder aside
    (`<dir>.trash-<stamp>`); the message shows that path (§9.7).
- **Environment** (Fable 21, 26): `requirements.txt` goes through `envs.normalise` and the existing
  allowlist review (`EnvConfirm`); lines it drops (`-…`, URLs, paths) are shown in the UI, not silently
  lost; `pytest` is always added. A run on a remote runner doesn't need the env installed locally first.
  Experiments' env hashes count as in use for Clean up (`impl.py:1283`, `:1297`, `:1309`).
- **Not in M9a** (stated): secrets in runs (runs get the scrubbed env; no `HF_TOKEN`); datasets for
  experiments (remote disks are ephemeral, so a run downloads its own data each time); TensorBoard for
  experiments; RunPod for experiments (until the outputs and grace rule is settled for pods).
- **Runner per experiment**: the shared runner menu and confirmation are generalised from
  `RunnerPicker` / `RunpodConfirmDrawer` (now level-bound) to take an owner; estimate and choice
  endpoints per owner (Fable 25).
- **When a run ends**, `finish` adds a `run` entry to the experiment's journal; the learner writes what it
  shows under it.
- **Where experiments start**: Questions → **Start experiment** (now enabled; title, hypothesis and papers
  from the idea; the idea moves open → exploring only); the Journal page → **New experiment**. (Pass 4's
  entry point waits, Fable 35.)
- **The Journal page** (`/journal`, nav after Questions): a timeline across experiments, grouped by day;
  filters by experiment and kind (note / run); a free note can carry a paper; experiments listed with
  status, papers and the last entry.
- **The experiment page** (`/journal/$id`): header (title, status, papers, the idea it came from; Open
  folder, Export Markdown), files and editor, Run (command, runner, time limit), runs, its entries and a
  composer. Export is per experiment.
- **Tests**: from an idea (links, status rule); the folder; the snapshot (exclusions, size cap); a local
  run → a `run` entry whose cost and status are read live; outputs under `runs/<id>/outputs/` and the
  cap; SSH run on the fake host; stop; removal (soft, folder moved aside, refused while running); Clean up
  keeps experiment envs; the export contains the entries; dropped requirement lines reported.

- **Changed during the build** (2026-12-18):
  - The runner choice on an experiment is a plain select of Local and SSH runners, not the generalised
    `RunnerPicker`: with RunPod out of M9a-2 there is nothing to confirm. Generalising the picker and
    its paid confirmation per owner moves to M9a-3, where Modal needs it.
  - The export is served with a file name (`Content-Disposition`) and saved through the shared
    `download()`; the same fix repaired M7's notes export, which had been 403.

## 9.3 M9a-3: Modal
- **A runner row** `id='modal', kind='modal'` like RunPod (Fable 6); settings in Preferences → Compute:
  token id and secret (two keyring entries, write-only; "Save and test" calls `hello()` and names the
  workspace), default GPU (CPU only, T4, L4, A10, L40S, A100-40GB, A100-80GB, H100; count 1 only, Fable
  35), per-run budget, monthly cap.
- **One client** (Fable 20): an adapter built from `Client.from_credentials`; every SDK call passes
  `client=`; an offline test asserts it. `modal` is imported lazily, so the app starts without it.
- **Install id** (Fable 22): a random id in settings; every sandbox is tagged
  `{"paperpath": <install id>, "run": <run id>}` at creation and lives in the app `paperpath`.
- **The run** (`ModalBackend`):
  1. `prepare`: build the image (`debian_slim` + the run's packages, cached by env hash) as a visible
     step: status `provisioning`, build output in the run log, before any sandbox exists (Fable 21).
  2. `push` (before acquire): upload the run directory to the install's Volume
     (`paperpath-<install id>`) at `runs/<run id>/` (Fable 1, 2).
  3. `acquire`: `Sandbox.create("python", "/pp/wrapper.py", …, volumes={"/pp/vol": volume}, tags=…,
     timeout=<deadline>, gpu=…, cpu=(2, 2), memory=(8192, 8192))`. Tags are the handle saved before
     anything exists: teardown, reattach and the sweep find the sandbox by tag, never only by a stored id
     (Fable 3). The sandbox id is saved too, once known.
  4. The wrapper is the main process, working in `/pp/vol/runs/<run id>/`: its log, state, report and
     outputs are on the Volume, so they survive the sandbox ending, and a closed laptop (Fable 1).
     - `os.setsid()` in `try/except OSError` (Fable 17).
     - The wrapper's own timeout is the sandbox timeout minus 2 minutes; if the sandbox ends with no
       `state.json`, the run is `timed_out` (Fable 17).
     - The exit code comes from `state.json`, not `poll()` (Fable 1).
  5. `poll`: the log by offset from the Volume (a few seconds behind); `sb.poll()` for the end.
  6. `stop`: `sb.exec("kill", "-TERM", <wrapper pid>)`, wait up to 30 s for `state.json`, pull, then
     `terminate()` (Fable 18).
  7. `pull`: from the Volume after the end (report → outputs (cap) → TensorBoard), then the run's folder on
     the Volume is removed.
  8. `release`: `terminate()` (a no-op if ended).
- **No `idle_timeout`** for runs: with PaperPath closed nothing is "active", and a healthy run could be
  killed. The hard `timeout` is the guarantee (records the decision M7's outline left open; Fable 21).
- **Orphans** (Fable 22): `Sandbox.list(app_id, tags={"paperpath": <install id>})` minus live runs and
  sessions; terminated, logged. Sandboxes tagged with another install id are listed in Compute, never
  touched. RunPod gets the same install-id rule (pod names `paperpath-<install>-<run>`; old-style names
  still recognised).
- **Exercises on Modal**: tests and training for levels 1–2. Level 3 (datasets) is not offered on Modal in
  M9a: the menu says why (Fable 27).
- **Errors**: Modal SDK exceptions are mapped to sentences, like RunPod's, never echoed raw; the token is
  covered by the logging-redaction test (Fable 38).
- **Tests**:
  - `FakeModal` implements the adapter with the real behaviours that matter (Fable 23): the main process
    is a session leader; the sandbox's files are gone after it exits (only the Volume survives); a timeout
    kill leaves no state; create blocks for a moment.
  - Cases: a run end to end; refused over budget, over the cap, and without a confirmation; a changed
    estimate at start; stop (signal, state, pull, terminate); PaperPath closed mid-run → reattach → finish;
    closed past the deadline → `timed_out`, charged at most the deadline; the sweep (ours terminated,
    another install's untouched); outputs over the cap.
  - An offline test that imports `modal` and checks with `inspect.signature` every method and keyword the
    adapter uses.
  - **Acceptance gate**: a live smoke script the user runs with their own token (`scripts/modal_smoke.py`,
    CPU only, cents): it creates, runs, reattaches, stops and sweeps, and prints pass/fail for each rule in
    §9.7. Claude never runs it. M9a-3 isn't called done until it passes.

### 9.3.1 As built (M9a-3), and where it differs
- **Order of a run:** `acquire` checks the estimate against the confirmation and saves the tags, then builds
  the image (status `provisioning`); `push` uploads to the Volume and clamps `run.json`'s timeout to the
  sandbox timeout minus 2 minutes; `start` creates the sandbox. Billing (`started_at`, the deadline) starts
  at `start`. Same steps as above, in the shared driver's order.
- **Image build output isn't streamed** line by line: the run log shows "Building the image…" and then the
  result or the mapped error. The SDK's build log isn't exposed through the adapter yet.
- **CPU and memory rates** (`modal_client.MODAL_RATES`): the GPU per-second rates were checked against
  Modal's pricing page on 2026-12-18. The CPU and memory rates are the list rates times 3 for sandboxes
  (non-preemptible). That 3× comes from a summary of the page, not its verbatim text. It errs high, so
  estimates overstate and never understate. An offline test fails once the table is over 120 days old.
- **One confirmation drawer** (`PaidConfirmDrawer`) for RunPod and Modal, for levels and experiments. For
  Modal it has no budget field: it uses the per-run limit from Compute, and shows it. One `PaidConfirm`
  model on the server serves both providers and both endpoints; `POST /runs/estimate` replaces the
  RunPod-only estimate for the UI (the old route stays).
- **Experiments**: Local, SSH and Modal. RunPod experiments are still deferred.
- **The smoke script** uses a fresh throwaway install id, so it can't touch the user's real sandboxes. It
  leaves one empty Volume, `paperpath-<throwaway id>`, and prints the command to delete it.
  `--fake <folder>` runs the same script against FakeModal; that only checks the script's own logic. The
  gate is still the live run.
- **Status:** built and tested offline (FakeModal: integration tests and the headed scenario, section M).
  **Waiting on the live smoke run** (§9.3 gate).

## 9.4 Not changed
- `envs.env_hash` stays a cache key (it includes the Mac's platform); it is not presented as describing
  the remote environment (Fable 37).

## 9.5 Data and migrations
- M9a-1 `0011_runs_owner.sql`: the `impl_runs` rebuild; `spend` replaces `spend_ledger`.
- M9a-2 `0012_journal.sql`: `experiments`, `experiment_papers`, `experiment_items`, `journal_entries`.
- M9a-3: no tables (the Modal runner row is inserted on first save, like RunPod's).
- After each: `db dump-schema`, `db gen-models`, `test_schema_guards`.

## 9.6 Prices
- One dated constant, `MODAL_RATES = {"as_of": "2026-12-18", …}`: per-second GPU rates from Modal's pricing
  page, and the sandbox CPU and memory rates. The estimate uses the cpu/memory **limit** (request =
  limit), since usage above the request is billed (Fable 19).
- The drawer says "estimated from Modal's published rates of 18 Dec 2026", links to Modal's usage page,
  and says what happens if PaperPath is closed (the run continues; the result is collected next time).
- A test fails once `as_of` is older than 120 days, so the table is checked.

## 9.7 Safety and money rules (stated and tested)
- Nothing paid starts without a confirmation that showed at least the total the server recomputes.
- Every Modal sandbox has a `timeout` at or below the run's deadline; every pod has the dead-man.
- A run is never charged past its deadline or past when it ended.
- A Modal token or RunPod key goes only to its own API; never logged, never returned.
- The sweep touches only this install's sandboxes and pods.
- Nothing is deleted recursively: removed experiments are moved aside.

## 9.8 Screens to mock before coding (all three parts; one mock)
1. Preferences → Compute: the Modal card; spending per provider.
2. The paid-run confirmation, one drawer for RunPod and Modal (rate, longest run, at most, per-run limit,
   this month, what happens if PaperPath is closed).
3. Questions → Start experiment.
4. The experiment page (files, Run, runs, entries).
5. The Journal page.
6. The Runs page: experiment and exercise runs, provider per run, spending per provider.

## 9.9 Order of work
1. M9a-1: refactor → existing tests green → ledger + cost fix + rebuild → commit.
2. M9a-2: journal backend + tests → screens → headed scenario → commit.
3. M9a-3: Modal backend + fake + tests → screens → headed scenario → commit → the user runs the smoke
   script.
4. M9a-4 (§9.10): plan → Fable review → interactive mock → backend + tests → screens → scenario → commit
   → the user runs the two smoke scripts.
   Status 2026-12-19: done. Both live smoke scripts passed when the user ran them (runpod_smoke 7/7;
   modal_smoke 17/17 after the Stop fix 38be970).

## 9.10 M9a-4: choose the machine (GPU and CPU) per experiment; cheaper Modal; RunPod for experiments
Asked by the user on 2026-12-18, after M9a-3: "when starting an experiment we should be able to select the
gpu as needed", "also include cpu options". Facts checked live that day (RunPod with the user's key; Modal's
pricing page and docs).

### 9.10.1 What's wrong today
- An experiment has only a runner. Its GPU comes from the provider default in Compute; the confirmation
  can change the GPU for one run but forgets it. There's no CPU or memory choice anywhere.
- Modal: every sandbox *reserves* 2 cores and 8 GiB, and Modal bills max(request, use) at the sandbox
  (non-preemptible, 3x) rate, now confirmed. That adds ~$0.47/hr to every run: a T4 shows as $1.01/hr
  against its $0.54. Modal's sandbox minimum is 0.125 core and 128 MiB.
- RunPod runs exercises only; experiments can't use it. RunPod also offers CPU-only pods.

### 9.10.2 The machine
- **One `Machine` value**, saved per experiment (migration 0013: `experiments.machine_json`, NULL means
  "the provider's defaults from Compute"):
  - Modal: `{gpu: "" | "T4" | … , cpu: cores, memory_gib}`.
    - GPUs: CPU only, T4, L4, A10, L40S, A100 40 GB, A100 80 GB, RTX PRO 6000, H100, H200, B200, B300.
      Count is 1.
    - CPU cores: 0.5, 1, 2, 4, 8, 16. Memory: 1, 2, 4, 8, 16, 32, 64 GiB.
    - Default: 2 cores, 8 GiB.
  - RunPod: `{kind: "gpu", gpu_id, count 1–8, cloud}` or `{kind: "cpu", cpu_id, vcpu}`.
    - CPU pods take a type from `GET /v2/catalog/cpus` and a vCPU count, a power of two from 2 to 32.
      Memory follows the type (2, 4 or 8 GB per vCPU). Price is `securePerVcpu` × vCPUs.
    - Secure cloud only: the catalogue gives no community price.
- **Where you choose it:**
  - One shared `MachinePicker` component.
  - In the Start experiment drawer, a new "Where it runs" section: runner, plus the picker for a paid
    runner.
  - On the experiment's Run card: a one-line summary and a Change button, which opens the same picker.
  - In the paid confirmation drawer, preset from the experiment. A change there is saved to the
    experiment ("used for the next runs too"), so there is one source of truth.
  - Exercises keep the provider defaults, with the same picker in the confirmation, not saved per level.
- **Compute:** Modal gains default CPU cores and memory. Each provider card shows its GPU and CPU options
  with prices.

### 9.10.3 Modal: reserve little, cap at the choice
- `Sandbox.create(cpu=(request, cores), memory=(request, memory_gib*1024))`: the request is small (CPU only:
  ⅛ core, 1 GiB; GPU runs: at least 1 core and half the memory, §9.10.7 item 7) and the limit is the choice. Modal bills max(request, use), so what you pay follows what the run uses.
- The estimate still bills the **limits** for the whole run (the worst case), so "At most" never
  understates.
- The rate line splits the two parts: "T4 $0.54/hr + CPU and memory up to $0.47/hr (2 cores, 8 GiB)".
- GPU sandboxes' CPU and memory are also priced at the sandbox 3x rate. Modal's docs say GPU sandboxes can
  be preempted, so the real rate may be lower; 3x errs high.
- Tests: the create call's request is below its limit; the estimate equals the limits × time; the split
  adds up.

### 9.10.4 RunPod for experiments
- The same pod lifecycle as exercises: `stopAt`, `terminateOnExit`, the dead-man switch, the install-id
  name and the sweep.
  - GPU pods: as today.
  - CPU pods: `cpu: {id, vcpuCount}` instead of `gpu`. `disk` stays within vCPUs ×
    `maxContainerDiskGbPerVcpu`.
- The CPU catalogue's price unit isn't stated. It's taken as per vCPU per hour, as the pod's `cost` is.
  The live smoke check (§9.10.6) reads the created pod's `cost` and fails if it differs from the estimate.
- The estimate is recomputed on the server from the experiment's machine. The confirmation carries the
  machine, and the run is refused if the machine or the total changed.

### 9.10.5 Not changed
Level 3 datasets stay on RunPod GPU pods only. Local and SSH have no machine choice. There are no
multi-GPU Modal runs.

### 9.10.6 Tests and acceptance
- Unit:
  - machine validation: Modal's sets, GPU ids from the tables, RunPod vCPU a power of two within the
    type's min and max, Secure only for CPU pods;
  - the estimate from the machine (Modal split; RunPod GPU × count; CPU per vCPU);
  - Modal create keyword values;
  - a RunPod CPU pod body has `cpu`, no `gpu`, and its disk within the cap.
- Integration (fakes):
  - an experiment on Modal with a chosen machine, which the create call receives;
  - an experiment on RunPod, as a GPU pod and as a CPU pod (the fake RunPod gains `/catalog/cpus` and
    CPU pods);
  - the machine changed after the confirmation → refused;
  - NULL machine → Compute defaults;
  - the chosen machine persists across reloads.
- Headed scenario section: pick a machine in Start experiment; change it on the Run card; the
  confirmation shows the split; run on both fakes.
- Live checks, run by the user:
  - `modal_smoke.py` gains a check that a sandbox with request < limit runs.
  - A new `scripts/runpod_smoke.py` starts one CPU pod (2 vCPUs, about $0.06/hr) for a minute: create,
    run, stop, terminate, and `cost` against the estimate.

### 9.10.7 Fable review (13 findings, all taken)
1. **The monthly cap ignores the committed cost of live runs.** This is pre-existing, in M6 and M9a-3.
   - Today `month_spent` adds live runs' cost so far, and the cap is checked later, in `acquire`.
   - Fix: count `max(cost_estimate, cost_actual)` for queued, provisioning and running runs.
   - Check the cap inside the write transaction that inserts the run.
   - Test: two starts in quick succession can't pass the cap together.
   - Done first, as its own commit.
2. **The budget silently shortened a run.** `plan_run` caps the hours at budget ÷ price, while the drawer
   showed the full time limit.
   - Fix: when the budget buys less than limit + setup, the drawer says "stops after N min: your per-run
     limit".
   - Start is allowed, but the shortened time is the one shown and confirmed.
   - Test it.
3. **The confirmation must match the machine exactly.** The total alone isn't enough: a cheaper machine
   changed in another tab would pass.
   - `start_*_run` resolves the machine, with NULL becoming concrete defaults, inside its write
     transaction.
   - It requires equality with `confirm.machine` and stores the resolved machine on the run.
4. **Run-time code reads only the run's snapshot.**
   - `remote_ref_json` carries the full machine; `start`, reattach, `release`, `RemoteStatus` and journal
     entries all use it.
   - Change is disabled while a run is live ("used from the next run").
   - Test: edit mid-run, restart, reattach.
5. **The machine is stored per provider**, as `{"modal": {…}, "runpod": {…}}`.
   - Switching the runner shows that provider's saved machine, or its defaults, labelled as defaults.
   - It is validated against the current runner when estimating.
6. **RunPod's real price is checked at run time.**
   - After create, the pod's hourly cost is compared with the estimate. If it's higher, the pod is
     terminated and the run refused.
   - The field name is confirmed live first; the fake's `cost` is a guess.
7. **The Modal request for GPU runs is at least 1 core and half the chosen memory**, so the loader isn't
   starved while the GPU bills.
   - CPU-only runs keep the tiny request (⅛ core, 1 GiB).
   - Exit 137 → "ran out of memory: choose more memory".
   - The smoke check allocates above the request.
8. **CPU pods use a CPU image** (python3 and sshd) **and a disk within the type's cap.**
   - `runpod_smoke.py` also proves SSH, and that `stopAt` and the dead-man end a CPU pod.
9. **One estimate path, not forks.**
   - `estimate_for(owner, provider, machine)` with a per-provider rate function, used by both the drawer
     and `acquire`; the old RunPod-only estimate route is retired.
   - One `EXPERIMENT_KINDS` list.
   - No hard-coded "2 cores, 8 GiB" anywhere.
   - `plan_run` messages say "machine", not "GPU".
10. **Every Modal GPU id is checked offline** through the installed SDK's GPU parsing. Combinations Modal
    refuses are rejected at validation, not at start.
11. **Modal costs are labelled "at most $X"**, the worst case kept for the cap, with the usage-page link.
    PaperPath can't see Modal's actual bill per run.
12. **Estimates never write.** A machine changed in the confirmation is saved only when you press Start;
    Cancel leaves the experiment as it was. Exercises never save. Test both.
13. **Fakes and tests:**
    - FakeModal takes cpu/memory and rejects a request above its limit or below the minimums.
    - Fake RunPod requires exactly one of gpu/cpu, a power-of-two vCPU count, and gains `/catalog/cpus`.
    - Test: experiments whose runner is the default RunPod still demand confirmation.

## 9.11 The experiment workspace: every file full screen, a Colab-style file pane (2026-12-25)
The user: notebooks open full screen but other files open in the experiment page's small editor; make it
one full-screen view for every file, with a side pane listing all files, including attached volumes and
sub-folders, collapsed, with copy-path. Mock NeR4RsjE4TbDsWehSpvJH3 approved.
- **One route** `/journal/$expId/files?path=` (`path` = an experiment-relative path, or `vol:<name>/<rel>`
  for a volume file). It replaces `/journal/$expId/nb` outright (no redirect); every link to a notebook
  (Experiment.tsx, Entry.tsx, Runs.tsx, router) moves to it. The notebook editor's body becomes a component
  rendered inside the workspace; its kernel bar, cells, rename and `notebook.renamed` handling stay as built.
- **Layout.** Top bar: pane toggle (also ⌘B / Ctrl+B), "← experiment title", the open file's name, its
  save state; the experiment's Run button where it is today. Pane (280 px; at ≤ 760 px a drawer that closes
  on pick), then the file. The pane's open/closed state and which folders are open are kept per experiment
  in localStorage (a convenience; the page works without it).
- **The tree API.** `GET /experiments/{eid}/tree?dir=` lists one folder (lazy, on expand): entries
  `{name, kind: dir|text|notebook|image|other, size, editable, read_only, renamable}`, folders first, at most
  200 entries plus `more: n`. Unlike the editable list it includes `runs/`, `outputs/`, `sessions/`
  (read-only), still skips dot-files, `__pycache__` and symlinks. `GET /volumes/{vid}/tree?dir=` lists the
  latest version from its manifest (no disk walk), same shape, all read-only. Both return the folder's full
  path on this Mac for "Copy full path".
- **Opening.** Text (any UTF-8 file ≤ the editor cap): editable files in the editor as today; run-written
  and volume files read-only (`GET /experiments/{eid}/file` widened to read any listed text file; new
  `GET /volumes/{vid}/file?path=` for a version's text file, checked against the manifest). Images (png,
  jpg, gif, webp): a preview served with the right type and `nosniff` (SVG shown as text, never as an
  image). Anything else: a card with size, "In code" and "On this Mac" paths, Copy, Show in Finder.
  A banner on read-only files says why (written by runs / a saved version of a volume).
- **The pane.** Sections Experiment (marked as the working folder) and Volumes (each attached volume with
  rw/ro and its latest version; + Attach a volume… opens the existing attach control). + File and
  + Notebook at the top. Each row: click opens a file or toggles a folder; ⋯ (and right-click) menu: Copy
  path for code, Copy full path on this Mac, Open, Rename (the M9b §9b.11 rules), Add files… (volume rows;
  the M9c §c.12 drawer), Show in Finder (the shared `desktop` helper). "Copy path for code": an
  experiment-relative path (the kernel's and run's working folder on every machine), or
  `os.environ["PP_VOL_<NAME>"] + "/<rel>"` for volume files. The tree refreshes on `journal.changed`,
  `volumes.changed`, `notebook.renamed`.
- **The experiment page.** The Files card keeps its list (top level) with "Open files"; clicking any row
  opens the workspace. The embedded editor leaves the page; its autosave, rename and new-file code move
  into the workspace (one copy of each).
- **Tests.** Unit: the tree listing (caps, kinds, read-only/renamable flags, skips, symlink and `..`
  refusal, volume tree from the manifest), the widened file read, the volume file read, image serving
  headers. Frontend: copy-path strings, tree expand state. Headed (m9a.sh or m9b.sh): open a script, a
  notebook, a run log, a volume CSV, an image, a binary; copy paths; rename from the pane; pane at 390 and
  1280 px; the old `/nb` links gone.

**Status (2026-12-25): built.** Backend: `services/exp_files.py` (one path check for tree, read and image:
no `..`, dot parts or `__pycache__`, `check_inside`, a regular file by `lstat`; strict UTF-8 and NUL → 415;
200-entry pages with `offset`; a volume's per-folder index from its manifest, cached by `(vid, n)`;
`in_snapshot` and `kernel_live` on rows), routes `GET /experiments/{eid}/tree|entry|file|image`,
`POST …/reveal`, `GET /volumes/{vid}/tree|entry|file|image` (reads carry `n`), `POST /volumes/{vid}/reveal`
with a path; `desktop.open_in_finder` reveals a file; `ex.read_file` removed. Frontend:
`/journal/$expId/files?path=&vol=` (`WorkspacePage`; `/nb` removed, no redirect), `FilePane`,
`TextFile`/`ImageView`/`OtherCard`, `NotebookEditor` (the old page's body, flushes on unmount),
`AttachVolumeMenu` shared with the Volumes card, `lib/workspace.ts` (`pathsFor`, `copyText` with a fallback
when the clipboard API hangs), `api.blob`, `CodeEditor.readOnlyMessage`; the experiment page's Files card
is the top level with Open files. Deviations from the mock: the narrow-screen pane is the page's own left
drawer (not `ui/Drawer`, which opens on the right); the Run button reads "Run <command>…" from the
experiment's command; the "cwd" pill's tooltip carries the folder path. Tests: unit `test_exp_files.py`,
integration `test_workspace_api.py`, vitest `workspace.test.ts` and `FileView.test.tsx`; headed m9c
section W (script, notebook, run output, volume CSV, image, binary, copy paths, rename from the pane,
typing kept across a switch, Run…, ⌘B, `/nb` gone, 390 and 1280 px); m9a X and m9b F/N moved to the
workspace.

## §R Review log
**2026-12-18, Fable** (read-only, against the code). 39 findings; all taken:
- Blockers: Modal files vanish when the main process exits → run dir on a Volume (1); push can't follow a
  create that starts the command → push to the Volume first, the interface allows any order (2); a
  sandbox id isn't known before creation → tags at creation are the handle (3); `ON DELETE SET NULL` vs
  the CHECK → soft-delete, no CHECK (4); experiment runs fell out of reattach, `/runs`, busy, awards →
  owner hooks and LEFT JOINs listed (5); the RunPod-only confirmation gate → per backend (6); tests pin
  `Manager.remote`, `.closing`, `ws:` → kept as a facade (7).
- Seams: local is not detached (8); `{python}` per backend (9); `sync` for TensorBoard (10); one `finish`
  for every exit (11); experiments get their own snapshot (12).
- Migration and ledger: rebuild specifics (13); no `spend_caps` (14); every reader listed (15); cost to
  when billing stopped, also fixing RunPod (16).
- Modal: `setsid` and timeout margin (17); stop pulls before terminate (18); estimate on limits, dated
  rates (19); one client, no ambient credentials (20); image build as its own step; dropped requirement
  lines shown; no idle timeout (21); sweep by install id (22); fake fidelity, signature test, live gate (23).
- Gaps: experiment columns, derived folder (24); shared runner menu and drawer (25); envs for experiments
  (26); datasets not on Modal in M9a (27); no secrets in M9a (28); output cap, code snapshot (29); no
  TensorBoard for experiments (30); run entries read live (31); M9b/M10 room (32); Open folder, two keyring
  entries, lazy import, trash path (33).
- Scope: split into M9a-1/2/3 (34); cut `spend_caps`, multi-GPU on Modal, whole-journal export, the pass-4
  entry, RunPod for experiments (35).
- Nits: line numbers (36); env hash (37); redaction test (38); stale comments and copy (39).

Fable, 2026-12-25, §9.11 (workspace), read-only. 13 findings; 1–12 taken, 13 partly:
1. Only a local kernel's cwd is the live experiment folder; SSH/RunPod/Modal kernels run in `work/` (a
   `_walk` snapshot) and runs in `~/.paperpath/runs/<rid>` → "Copy path for code" gives the relative path
   only for files in the snapshot (what `_walk` sends); for `runs/`, `outputs/`, `sessions/`, dot-files and
   oversize notebooks it gives the full path labelled "this Mac only".
2. Modal kernels get no volumes; a kernel sees the version attached at its start → `env_name` comes from
   the server row, never rebuilt in the frontend; the pane says which version it shows ("latest vN; a
   running kernel keeps the version it started with"); the volume copy-path notes Modal isn't attached.
3. `<img src>` can't send the launch-token header → images are fetched with the header into a blob URL
   (as `download()` does); no query-token route; an image size cap.
4. `read_file` follows symlinks → one validator for tree, read and image: no `..`, no dot parts, no
   `__pycache__` in any part, `check_inside`, a regular file by `lstat`; `safe_rel` stays for writes only.
5. Binary decoded as text → strict UTF-8 plus a NUL check; failure → 415 → the "other" card; tree `kind`
   by suffix.
6. Switching files inside one route loses notebook/editor state → `key={path}` on the bodies and a flush
   on unmount (notebook and text editor); the text editor refetches instead of `staleTime: Infinity`.
7. Run doesn't wait for saves → the workspace keeps RunCard's Run (command, machine, cost, Continue from)
   on the experiment page; the workspace bar's "Run…" goes there after `settle()`.
8. Volume tree cost → a per-folder index cached by `(vid, n)`; reads carry `n`; the experiment tree uses
   `os.scandir` on one folder.
9. `more: n` gets an `offset` ("Show more").
10. Route: `{path}` or `{vol: <id>, path}`, the 200-char cap raised for paths; no path → main.py (as
    `firstFile`).
11. Everything tied to `/nb` and the embedded editor moves: the links (router, Entry, Runs, Experiment,
    Notebook `moveTo`), scenario scripts m5/m9a/m9b and `frontend/e2e/zzz-impl.spec.ts`, the dropped-reqs
    callout, the requirements invalidate, the rename cache move, `kernel_live` (added to the tree rows).
12. "A run log" isn't in the experiment folder → the headed test opens a run output file.
13. Overbuilt: stored folder-open state dropped. Kept, as the approved mock shows them: right-click, ⌘B,
    "+ Attach a volume…" (it opens the existing attach control, one shared component).
