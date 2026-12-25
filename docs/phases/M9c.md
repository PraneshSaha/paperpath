# M9c: volumes — named folders you attach to any run or notebook

The user's requests (2026-12-19), while reviewing M9b: "how do we ensure persistence of artifacts — model
file, checkpoint, output etc — … synced to a local volume once run is done and … seamlessly continue from
checkpoint — on both modal/runpod", then "I would want more general version where we will be able to
select the existing local volume and reuse in new run". The user approved the outline ("looks good").

Process: reviewed by Fable before any code (§R, 27 findings folded in); the Volumes page and the attach
picker are an interactive mock the user approves first. Shared by runs (M9a) and notebook sessions (M9b);
built after M9b-2a (the lease refactor).

**Split** (§R 26):
- **M9c-1** (meets the request): managed volumes; clone snapshots; attach read-only / read-write on Local,
  SSH, RunPod and Modal; interval and final sync with the RunPod fixes (§R 1–4); Continue from; the
  Volumes list.
- **M9c-2**: linked folders (read-only), import, the remote-copies UI, Modal versions by sub-path.
- **M9c-3 or dropped**: `outputs/` through the sync, datasets as volumes. Until then outputs work as today,
  and the docs say "write big files to a volume".

**Status (2026-12-20)**: M9c-1 step 1 built — volumes, versions and attaching on **Local** (backend only;
the screens come with the UI step). As built:
- `0019_volumes.sql` as in c.6 (plus `volume_attachments.resume_from` and `message`, `volume_versions.note`).
- `services/volumes.py`: names and `PP_VOL_*`; manifests (incremental sha256, symlinks and specials skipped,
  caps); versions by `cp -c -R -p` (APFS clone, probed; `copytree` otherwise, with a free-space check);
  pruning keeps the newest `keep_versions`, pinned ones and any version a live attachment started from;
  deletes go through `volumes/.trash/` and `_purge` (checked by place and name; the only recursive delete).
- Local runs: `attach` in the run's insert transaction (one writer: the partial unique index → a sentence);
  `prepare_local` clones each version into `work/<run>/` (read-only: `a-w`), sets `PP_VOL_*` and
  `PP_RESUME_FROM`; `release_local` in `_run_local`'s `finally` makes a read-write clone the run-end version
  and drops read-only ones; a failure keeps the clone and says where. `release_stale` at boot keeps what an
  interrupted local run wrote as a version marked partial.
- API: `GET/POST /volumes` (`from_run` = Keep outputs as a volume), `GET/PATCH/DELETE /volumes/{id}`,
  `PUT /experiments/{id}/volumes`; `POST /experiments/{id}/run` takes `continue_from`; the experiment
  carries `volumes` and each run its attachments.
- SSH, RunPod and Modal refuse an attached volume with a sentence until their step lands.
- Quota: `PAPERPATH_VOLUME_QUOTA_GB` (40) warns at attach; a pref with the UI step.
- Not yet: the sync protocol, RunPod fixes, Modal, the screens.

**Step 2 (2026-12-20)**: SSH and local notebook kernels. As built:
- `services/volume_sync.py` (`VolumeSync`, one per driver): the host keeps `volumes/<id>/cache/` (pushed
  by `rsync -rt --delete` from the version here, skipped when `volume_caches` says it's there; a lock per
  runner and volume) and a copy per run in `volwork/<run>/<id>/` (rw `cp -a --reflink=auto`, ro `cp -al`
  made `a-w`; BSD hosts `cp -Rp`); `PP_VOL_*` = `{run}/../../volwork/…`, `runs/<run>/volumes/<name>` links
  to it. A free-space check from `probe` before anything is sent.
- Back: a helper run by the env's python lists regular files with the host's clock; files quiet for
  `QUIET_S` (60 s; all at the end) come with `rsync -rt --files-from --partial-dir` into the local staging
  clone; a second listing drops files that changed meanwhile; listed paths are validated (`safe_rel`,
  `inside`). Every `SYNC_S` (600 s, env `PAPERPATH_VOLUME_SYNC_S`) from `follow`, and finally in `_end` —
  Stop too — where staging mirrors the host (deletions) and becomes the run-end version (3 tries; a failure
  says where the files still are and leaves the pre-run version as it was). The host's copies are then
  moved aside and removed (validated literal path). `finish` releases whatever never came back.
- Notebook kernels on this Mac attach the experiment's volumes in the session's insert transaction (one
  writer still holds), get the clones' variables in the kernel env, and release at `_end`.

**Step 3 (2026-12-21)**: RunPod fixes and volumes (backend; the drawer's volume lines and "keep the pod up"
come with the UI step). As built:
- **Dead-man** (`runpod.DEADMAN`): busy = a live wrapper, a `.heartbeat` younger than `FRESH_S` (120 s), or
  a `.syncing` marker younger than the idle limit; so a fresh heartbeat or a sync in progress keeps a pod
  whose run has ended (bounded by the deadline). A stale marker (PaperPath gone mid-sync) doesn't.
  `PP_GRACE_S` = max(grace, keep-up).
- **Heartbeat around every transfer**: `Remote.beating` touches the heartbeat every `BEAT_S` (45 s) for
  backends with a dead-man, around everything from install to start (install, volumes, dataset, run
  folder) and around `_collect` (report, outputs, the final sync, with `.syncing`, removed after).
- **Volumes on a pod**: `VolumeSync.attach(direct=True)` sends each version straight into
  `volwork/<run>/<id>/` (no cache; ro made `a-w`), in an `asyncio.TaskGroup` with the env install (SSH
  uses the same group). Uploads of 32 MB or more record the runner's `upload_bps` (running average).
- **Estimate** (`attached_volumes` → `runpod.plan_volumes`): the run's own attachments at acquire, the
  experiment's volumes plus a Continue-from one in the drawer, so both see the same versions. Upload (worst
  case: half the measured rate, else 4 MB/s of a 4–10 MB/s range), the reserve (read-write volumes back,
  each at least `RW_MIN_BYTES` = 1 GB, plus `keep_minutes` ≤ 120), and the disk (default 40/20 GB, or half
  that plus the attached GB). `setup_s` += upload + reserve. A CPU pod whose cap can't hold the disk is
  refused with a sentence. The estimate returns `volumes` and `setup_minutes`.
- **The reserve**: the wrapper's limit = min(run limit, deadline − reserve − now − 30 s) (refused under a
  minute); the budget stop fires at budget − price × reserve.
- **Final sync**: tries `FINAL_TRIES` (3) and then retries while within the reserve (never past the
  deadline). A failure ends `partial` (what the interval syncs brought is kept as a version noted
  "partial: as of the sync at …") or `failed` (the run says the newest version and its date); either says
  the rest is lost with the pod. `release` records `released_at`; `billed_until` ends there.

## c.0 What exists today (read from the code)
- **Outputs**: the transfer skips files over 200 MB (`remote.py:568-569`, Modal `remote_runs.py:1165`), the
  experiment keeps 200 MB in total (`experiments.py:30`, `:412-433`), and a pull is killed after 600 s
  (`remote.py:570`). Then RunPod terminates the pod (no persistent disk, `runpod.py:10`) and Modal removes
  the run folder from the Volume (`remote_runs.py:1196`). A 1 GB checkpoint is lost on both; a pod that
  dies mid-run loses everything.
- **No resume**: nothing passes a previous run's files to a new one.
- **RunPod dead-man** (`runpod.py:82-100`): after `state.json` exists it exits once older than
  `PP_GRACE_S` (600 s); with no wrapper alive it exits after 120 s + `IDLE_S` (900 s) without a heartbeat,
  which is touched only around runs (`remote_runs.py:878-892`, `:1370`) — **not during `push_dataset` or
  `install_env`** (an existing bug for long uploads, fixed here). The deadline is `min(timeout + SETUP_S,
  budget / price)` (`runpod.py:171-172`) and only Modal clamps the run's own timeout below it
  (`remote_runs.py:1054-1056`). `_end` swallows pull errors and then terminates (`:1439-1447`, `:1494`).
- **Modal**: one Volume per install, mounted at `/pp/vol` (`modal_client.py:29`, `:256-262`); writes in a
  sandbox reach the client only after commits (background, and at the end; M9a.md:41-42); `read()` loads a
  whole file into memory (`:318`); `Adapter.create` takes one install Volume (`:179`, `:286`).
- **Confirmations**: `EnvConfirm` is the package-install confirmation; `PaidConfirmDrawer` (in
  `RunnerPicker.tsx`) is the paid one; Local and SSH runs start without a confirmation (`impl.py:977`).
- **This Mac's rsync is openrsync** (protocol 29): `--partial`, `--partial-dir`, `--files-from`,
  `--link-dest`, `--max-size`; no `--info=progress2`. Pods have rsync 3.x.

## c.1 What a volume is (M9c-1: managed only)
- A **named folder on this Mac** in `~/.paperpath/volumes/<id>/` (paths always derived from the id). Name:
  `^[a-z][a-z0-9-]{0,39}$`, unique among live volumes; its env name `PP_VOL_<NAME>` (upper, `-`→`_`) is
  unique too. Created empty, or from a run's outputs (copied, M9c-1; see c.4).
- **Manifest**: regular files only (symlinks, devices skipped), each with path, size, mtime_ns, sha256
  (re-hashed only when size or mtime changed); a file-count cap (100 000) and per-file cap (20 GB).
- **Versions** (§R 5, 6): a version is a complete, immutable tree plus its manifest, made with **APFS clones**
  (`cp -c`, probed at runtime; a full copy where clones aren't available). **Never hardlinks** between
  anything writable and anything else. Kept per run: a **protected pre-run version** and **one version at
  run end**; mid-run syncs go to a single in-progress staging tree, not new versions. Keep the last N run-end
  versions (default 3); a version pinned by a live attachment or by "Continue from" is never pruned.
- **Quota** (§R 8): default 40 GB of managed volumes (a pref), checked **at attach** with a warning, never by
  refusing a sync back. Every sync checks `shutil.disk_usage` first and stops with a sentence before
  filling the disk.

## c.2 Attaching
- Default attachments are saved on the experiment (`experiment_volumes`, like its machine) and shown on the
  experiment page; the paid confirmation and Start kernel show them again with sizes for that machine.
- Each attachment is **read-only** (a fixed version) or **read-write** (one writer per volume at a time; a
  read-only attach of a volume with a live writer gets its last version).
- **The contract is `PP_VOL_<NAME>`** (an absolute path on the target). On targets where it's possible, a
  convenience link `volumes/<name>` is created *on the target*, never in the local run folder (`push_run`
  would ship a Mac symlink). On Modal volumes mount at `/pp/v/<name>`, not inside the install Volume.
- `PP_RESUME_FROM` is set by "Continue from" (c.5).

## c.3 Moving data (one `VolumeSync` with a lease; per backend)
| target | to the machine | back (read-write) |
|---|---|---|
| Local | read-write: the run works on a **clone** of the pre-run version, which becomes the run-end version (the managed folder is never written by the run); read-only: a clone of the version | — (already local) |
| SSH | rsync by the manifest's file list into a per-target cache `volumes/<id>/`; read-write runs get a real copy (`cp -a --reflink=auto`); read-only runs a `chmod a-w` hardlink tree of the cache | the sync protocol below, while PaperPath is open |
| RunPod | rsync straight into the run's folder (no cache), **in parallel with `install_env`**; disk sized from the attached bytes | the same |
| Modal | the install Volume, `volumes/<id>/v<n>/`, uploaded once by diff against the Volume's real listing, mounted with `with_mount_options(sub_path=…, read_only=…)` (pending the spike's file-count check; else one Volume per volume) | pulled by streaming (`read_file_into_fileobj`) into staging |

**The sync protocol** (§R 7, 24): a small remote helper lists regular files that have been quiet for 60 s
**by the remote clock**, with size and mtime_ns; those are pulled with `rsync -rt --files-from` (never `-a`,
never `--inplace`) into a local staging tree; the helper re-stats and any file that changed is dropped;
every path is checked to resolve inside staging; files are hashed locally; the version is an atomic rename
of staging. **Deletions**: the run-end version is exactly the remote listing (old versions keep their
files), so rotating checkpoints don't grow the volume. Timeouts scale with size; transfers resume
(`--partial-dir`). One live check of the flags against a pod's rsync 3.x.
- **When**: every 10 minutes (a pref) while PaperPath is open, and at every end. SSH/RunPod sync only while
  PaperPath is open — stated in the drawer.
- **Checkpoints that are safe to take**: the template writes `name.tmp` then `os.replace`; directory
  checkpoints get a `.complete` file last. Continue from picks only complete ones.

**RunPod fixes** (§R 1–4, 16, 17):
- A heartbeat task runs around **every** transfer (`install_env`, dataset and volume pushes), so long
  uploads aren't killed by the idle limit (also fixes today's dataset bug).
- The dead-man treats a `.syncing` marker or a fresh heartbeat as busy after the run ends, bounded by the
  deadline; the drawer offers "keep the pod up to N min after the run so it can be collected (billed)".
- **The reserve exists**: the wrapper's timeout = deadline − reserve − now; the budget stop fires at budget −
  price × reserve; `plan_run(setup_s = SETUP_S + upload estimate + reserve)`; `estimate_for` takes the
  attached volumes, in both the drawer and the acquire re-check. Upload estimates use a rate measured per
  runner (a range until there is one).
- **A failed final sync is not swallowed**: the attachment ends `synced | partial | failed`; with time left
  it retries within the reserve and holds the pod; the run says what was lost and the age of the last
  complete version. `billed_until` uses the real release time.
- Disk: sized from attached bytes (×2 when copied); a CPU pod over its cap is refused with a sentence; SSH
  checks free space (`probe`'s `free_kb`).

**Modal** (§R 10–15): durable **up to the last commit** (not "as soon as written"); the pull home is a
persisted per-attachment state resumed at boot, and the read-write lease is held until it's done. A version
that exists on Modal but isn't downloaded yet is recorded as such, so Modal-to-Modal Continue from needs no
transfer. Storage: the rate is checked on Modal's pricing page at build time and stored dated in
`MODAL_RATES`; Volume data is shown on the Volumes page and before `remove_runner` deletes the token.
FakeModal gains commit semantics (the client sees writes only after a commit; a kill drops uncommitted
ones), `create(volumes=…)` and sub-path mounts. **The spike** (the user runs it, with M9b's): commit latency
for a 3 GB file, behaviour at `terminate` and timeout, whether `sync` on the mount forces a commit, the
Volume file-count limit.

**Spike results** (2026-12-21, the user's live run, modal 1.7.1, V1 CPU sandboxes,
`~/.paperpath/spikes/modal-spike-20261221-190909.json`):
- Writes reached this Mac **without** a commit after 6.7 s (Modal commits in the background); `sync <mount>`
  returns at once and makes a small file visible in 0.4 s; a 3 GB file in 22.6 s; a 50 MB / 200-file outputs
  folder in 6.8 s.
- Uncommitted writes **survived** both `terminate` and the sandbox timeout.
- Sub-path + read-only mounts work: the sandbox saw only its folder; writes refused with EROFS (30).
- Append + atomic rename read from the Mac: never torn, the log never shrank.
- 100,000 files written in 44.6 s. The follow-up (F4) found them all, but a **recursive `listdir` of
  that many fails** (`StreamTerminatedError: Connection lost`) every time; listing folder by folder works.
  → `ModalClient.listdir` walks folders non-recursively (the adapter passes `recursive=True` today).
- A file uploaded from the Mac never appears in a running sandbox's mount (no `reload()` inside: sandboxes
  have no Modal identity), so a volume must be uploaded before the sandbox starts (as planned).
- Transfer over the user's link: download 2.6 MB/s (3 GB in 20 min), upload 3.0 MB/s. Estimates must use
  measured rates (as RunPod's `upload_bps`) and warn on large pulls.
- Cost of the whole spike: ≤ $0.45.

## c.4 Outputs (M9c-1)
Unchanged except **Keep as a volume**: copies a run's `outputs/` into a new managed volume (a clone where
possible). Outputs through the sync is M9c-3 or dropped (three copies of GBs otherwise).

## c.5 Continue from a checkpoint
A run that ended with a read-write volume offers **Continue from `<volume>` v<n>**: a new run of the same
experiment with it attached read-write and `PP_RESUME_FROM` = the newest *complete* checkpoint
(`*.pt|*.pth|*.ckpt|*.safetensors`, or a `checkpoint-*/` with `.complete`; the pattern is editable per
experiment), else the volume root. The template `main.py` and a notebook snippet show save-to
`PP_VOL_<NAME>` and resume-from `PP_RESUME_FROM`; the user's code decides.

## c.6 Data model (`0019_volumes.sql`)
- `volumes (id 'vol-'+12 hex, name, env_name, keep_versions, checkpoint_glob, created_at, archived_at)` with
  partial unique indexes on `name` and `env_name` `WHERE archived_at IS NULL`.
- `volume_versions (volume_id → CASCADE, n, files, bytes, state local|remote_only, run_id → impl_runs ON
  DELETE SET NULL, session_id → notebook_sessions ON DELETE SET NULL, pinned, created_at, UNIQUE(volume_id, n))`.
- `volume_attachments (id PK, run_id → impl_runs ON DELETE CASCADE, session_id → notebook_sessions ON
  DELETE CASCADE, CHECK exactly one, volume_id → volumes RESTRICT, mount_name, mode ro|rw, version_in,
  version_out, state active|syncing|released, sync_state synced|partial|failed, last_sync_at,
  UNIQUE(run_id, volume_id), UNIQUE(session_id, volume_id))`, with a UNIQUE partial index on `(volume_id)
  WHERE mode = 'rw' AND state != 'released'`.
- `volume_caches (volume_id → CASCADE, runner_id → runners ON DELETE CASCADE, version, synced_at,
  UNIQUE(volume_id, runner_id))` (SSH and Modal; RunPod has none). `experiment_volumes (experiment_id,
  volume_id, mode)`. `experiments.SKIP_DIRS` gains `volumes`. Manifests live beside the versions.
- **Lease lifecycle** (§R 19): the attachment's sync loop belongs to the lease, not to `follow`, so reattach
  and sessions share it; states `active → syncing → released`, cleared in `Remote.finish`, the local run's
  `finally`, session end, and a task after boot (not in `sweep_interrupted`'s transaction). A lock per
  (target, volume) around cache pushes.

## c.7 Screens (to mock)
- **Volumes** (a tab in Runs): name, size, versions, last used by, where it's cached; New volume; a volume's
  versions with the runs that made them, top-level files and sizes, keep N, checkpoint pattern.
- **On the experiment**: attached volumes (ro/rw); the paid confirmation lists them with the bytes to send
  for that machine ("on Modal already: nothing to upload" / "RunPod: 3.4 GB, about 6–15 min, billed"),
  the reserve, and "keep the pod up after the run".
- **On a run**: "Synced 4 min ago · gridpool-ckpts (staging, 3 files, 3.4 GB)", the run-end sync state;
  **Continue from …**; **Keep outputs as a volume**.

## c.8 Safety
- **Names and paths**: volume ids `fullmatch` `vol-[0-9a-f]{12}` before any local or remote path is built;
  names never reach a shell or a remote path. Pruning a version or removing a remote copy builds the path
  from the validated literal, prints it, moves it aside, then deletes the single named path; never a
  recursive delete of a computed path that could be empty (the user's standing `rm -rf` rule). FakeModal
  keeps "never deletes recursively".
- **Pulls are untrusted**: `-rt` only, `--files-from` list, staging, every path checked inside it, no
  symlinks created locally; pushes go by the manifest's file list, so symlinks never leave.
- **Linked folders (M9c-2)**: read-only only; resolved at link and every attach; refused for `/`, `$HOME`,
  `~/.paperpath`, `~/.ssh`, `~/Library`, a symlink, or a path inside or containing another volume;
  `st_dev`/`st_ino` re-checked at attach; the file-count cap applies.
- **Money**: uploads, the reserve and "keep the pod up" are in the worst-case estimate; Modal storage is
  shown; RunPod network volumes are not in M9c (the only design that survives a closed laptop without
  re-uploads; stated in c.9).

## c.9 Not in M9c
Read-write linked folders; RunPod network volumes; sharing between installs; object storage; two writers;
outputs through the sync and datasets as volumes (M9c-3 or dropped).

## c.10 Tests and acceptance
- **Unit**: manifest (incremental hashing, symlinks skipped, caps); clone versions — an in-place overwrite
  (`open('wb')`) by a run leaves the pre-run version byte-identical; pruning never drops a pinned version;
  the quiet-file listing and re-stat drop; a rotating-checkpoint run's run-end version has only the
  latest files; Continue from skips a torn `checkpoint-*/` with no `.complete`; names and env names;
  path checks on a malicious listing (`../`, symlinks).
- **Integration**: Local; SSH over the sshd fixture (cache reused, second run sends nothing, interval sync,
  final sync on Stop); RunPod with the real `DEADMAN` in `fake_runpod` (a final sync longer than the grace;
  an upload longer than the idle limit; the reserve; a failed final sync reported with the right lease
  state; a too-small disk refused; the estimate equal in the drawer and at acquire); Modal with FakeModal's
  commit semantics (uncommitted writes lost on a kill; a restart mid-pull resumes; sub-path read-only mount);
  Continue from → the new run sees the checkpoint.
- **Headed**: `scripts/scenarios/m9c.sh` (create, attach, a run writing checkpoints, sync status, Continue
  from, Keep outputs as a volume; 390 and 1280 px).
- **Live** (the user runs them): the Modal spike items above; a RunPod and a Modal run that writes a
  checkpoint, then Continue from it; the rsync flags against a pod.

## c.11 Order of work
1. Plan → Fable review → fold in (done). 2. Mock → the user approves. 3. After M9b-2a: M9c-1 backend
(volumes, versions, Local + SSH) → commit; RunPod fixes + sync → commit; Modal (after the spike) →
commit; UI → commit. 4. M9c-2. 5. Decide M9c-3.

## c.12 Add files to a volume; Show in Finder (M9c-2a, 2026-12-25)
The user couldn't put files into a volume except through a run. Mock 5AnGaNpb67HRqJaTnNLczj approved, plus:
the same **Add files…** on each attached volume in the experiment's Volumes card (one shared drawer).
- **Picking on this Mac.** `POST /system/pick {kind: "files"|"folder"}` runs the Mac's own picker
  (`osascript` `choose file … with multiple selections allowed` / `choose folder`; a user cancel → empty).
  It returns `{token, items:[{name, path_display, files, bytes, zip?:{files, bytes}}]}`; the real paths stay
  on the server under the token (short-lived, in memory). **Add accepts tokens, never raw paths**, so no
  page or caller can make PaperPath read an arbitrary path. Not macOS → the picker buttons are hidden and
  drop is the only way.
- **Dropping.** `POST /volumes/{vid}/uploads` (multipart, streamed to `volumes/.staging/up-<hex>/`, size
  checked against the disk and the caps as it streams) → a token for the same add.
- **Add.** `POST /volumes/{vid}/add {tokens, into, unzip}` starts one background add per volume:
  1. refuse while the volume has a live writer; take a writer lease for the add so no run or kernel attaches
     read-write meanwhile (the existing one-writer rule);
  2. `_room_for` the added bytes; quota warns, never refuses (as at attach);
  3. stage: `clone_tree` the latest version, then copy each source in under `into` (`cp -c` where clones
     work); `into` checked like a file path (relative, no `..`, `_PART` names, ≤ 3 deep);
  4. unzip (when asked) with `zipfile`, member by member: refuse absolute names, `..`, symlinks; cap total
     uncompressed bytes and file count by the existing caps and the disk check (zip bombs);
  5. `manifest(tree, prev)`; `commit_version` as v(n+1), note "Added from this Mac"; `set_read_only`; prune
     as usual; release the lease; publish `volumes.changed` with progress `{vid, done, total}` while copying.
  **Stop** (`POST /volumes/{vid}/add/stop`) cancels between files, `discard_staging`, releases the lease;
  the volume is unchanged. A restart mid-add: the stale lease and staging are cleaned like any other.
- **Show in Finder.** `POST /volumes/{vid}/reveal` → `open <version_dir(latest)>` (macOS only; else hidden).
  Versions are already read-only (`set_read_only`).
- **Screen** (as the mock): Add files… and Show in Finder on the volume detail; Add files… per attached
  volume on the experiment page; drawer: Choose files / Choose a folder / drop; picked list with ✕; "Put
  them in"; "Unzip .zip files" only when a zip is picked; the summary (vN+1 = vN + k files, size, quota,
  name clashes replace in the new version); Save as vN+1 → progress, Close keeps it going, Stop. Add
  disabled with a line while a writer is live. New SSE names in lib/sse.ts.
- **Tests.** Unit: tokens only (a raw path refused), `into` checks, unzip safety (zip-slip, symlink member,
  bomb cap), name clashes replace, the previous version byte-identical, Stop leaves no version and no
  staging, writer refusal, lease blocks a read-write attach meanwhile. Integration: pick (osascript faked),
  upload, add, reveal (faked `open`). Headed in `m9c.sh`: add from a faked pick with unzip, from a drop, from
  the experiment page; the new version and files show; Stop; writer-live disabled; 390 and 1280 px.
- **Status (2026-12-25): built.** `services/volume_add.py` (sources, describe, uploads, staging, unzip, the
  background add), `services/desktop.py` (Finder and the picker in one place; `experiments.open_folder` uses
  it; dev fakes `PAPERPATH_FAKE_OPEN` / `PAPERPATH_FAKE_PICK`), `volumes.py` (read-only versions in
  `commit_version`, writable clones, `ADDS`, `reveal`, the boot `sweep`), routes in `api/volumes.py`, the
  shared `components/volumes/AddFiles.tsx` on Runs → Volumes and each attached volume of an experiment.
  Two departures, both checked: remote read-write copies and the host cache's folders get an explicit
  `chmod u+w` after sending instead of rsync `--chmod` (macOS's rsync didn't apply it; the SSH test caught
  a read-only checkpoint); the experiment card keeps its Read-only / Read-write switch where the mock showed
  a pill. Pick tokens dropped (Fable 11). Tests: `test_volume_add.py` (unit), `test_volume_add_api.py`;
  tests that seeded files into versions go through `tests/backend/fixtures/volumes.seed`. Headed m9c 47/47
  (V E P A L Z; new A1–A15, E6b).
  **For the user to check live** (nothing here opens a real picker or Finder): Choose files… brings the
  Mac's picker to the front over the browser; macOS may ask PaperPath's process for access to Downloads,
  Desktop or Documents the first time (a refusal shows a sentence naming the folder); Show in Finder opens
  the newest version; adding the KTH `walking.zip` (242 MB) with Unzip gives `walking/` with 100 clips.

## §R Review log
Fable, 2026-12-19, read-only. 27 findings; all accepted.
1–4. RunPod: the dead-man kills the final sync and long uploads; no reserve; a failed sync swallowed then
     terminated → `.syncing`, heartbeat around transfers, reserve clamps, sync states, real release time.
5. Hardlinked versions corrupted by in-place writes → APFS clones / real copies; ro hardlinks `a-w`.
6. Pruning drops the pre-run state in minutes → pre-run + run-end versions, staging mid-run, pins.
7. Skip-recent too weak, verification undefined → remote quiet listing, staging, re-stat, local hash,
   `.complete`, tmp + replace; no 30 s trigger.
8. Deletions; quota refusing a sync → run-end version = remote listing; quota at attach; disk check.
9. Read-write linked folders have no versions → read-only only.
10. Modal durability overstated → "up to the last commit"; spike; FakeModal commits.
11. One live Volume can't hold fixed versions → `v<n>/` sub-paths, mounted read-only.
12. Nested mounts, adapter gaps → `/pp/v/<name>`, `PP_VOL_*` contract, `create(volumes=)`, `USES`.
13. Whole-file reads → streaming into staging.
14. Background pull races release → persisted sync state, lease held, remote-only versions.
15. Storage cost and orphans → dated rate, shown, sweep lists `ppv-*`, `remove_runner` warns.
16–17. Disk sizing; upload billed → sized disk, parallel with install, measured rate.
18. openrsync → flags checked, no progress2, live check on a pod, size-scaled timeouts.
19. Lease lifecycle → states, owner, lock per target, loop on the lease.
20–21. Schema → FK'd attachments with a CHECK, partial unique indexes, derived paths, cascades,
       `experiment_volumes`, SKIP_DIRS.
22. Datasets entangled → out of M9c-1 (M9c-3 or dropped).
23–25. Linked paths, untrusted pulls, names and deletions → c.8.
26. Split → M9c-1 / 2 / 3.
27. Missing tests → c.10.

Fable, 2026-12-25, §c.12 (add files, Show in Finder), read-only. 13 findings; all taken:
1. Versions aren't read-only today, and `cp -p` clones would inherit read-only modes → `commit_version`
   makes every version read-only after the rename (one place); `clone_tree` restores u+w on the clone;
   `rsync_push` gets `--chmod=u+w`; a test runs a read-write run after an add.
2. A "writer lease" doesn't fit `volume_attachments` (run xor session) → no row: `rt.parts["volume_adds"]`
   `{vid: task}` registered inside the `db.write()` that checks for a writer; `attach()` and `remove()`
   refuse while an add runs; re-checked at commit; covers two adds.
3. Nothing cleans staging at boot; `up-<hex>` fails `discard_staging`'s name check → `_staging()` names
   only; a boot sweep of `.staging` through `discard_staging`; abandoned uploads dropped when the drawer
   closes.
4. A remote read-write run's final pull drops names `safe_rel` rejects → every added, uploaded and zip
   member path passes the same check (and a top-level `.pp-partial` is refused); a refused name is listed
   in the summary, never silently dropped.
5. `UploadFile` spools the whole body first → one raw-body `PUT /volumes/{vid}/uploads/{upload}?path=…`
   per file, read with `request.stream()` into staging with the caps checked as it streams, then
   `os.replace` into the tree; folder drops via `webkitGetAsEntry`.
6. Stale hashes (`cp -p` keeps mtimes) and symlinks → added paths dropped from `prev` before `manifest`;
   `scrub` before `manifest`; picked symlinks resolved at pick; sources inside `~/.paperpath` refused.
7. osascript → `asyncio.create_subprocess_exec`, one picker at a time (409), killed on client disconnect;
   JXA emitting POSIX paths as JSON; cancel (-128) → empty, other errors a sentence; the app activated so
   the dialog comes to the front (checked live by the user); the pick summary walks in a thread with the
   100 000-file cap; EPERM (macOS privacy) → a sentence naming the folder.
8. Progress on `volumes.changed` would refetch everything → a throttled `volumes.add` event; the add's
   state in `view` so a reopened drawer shows it.
9. Stop can't interrupt one big `cp -R` → copy file by file (`cp -c` per file), check Stop between files;
   hashing counted in the progress.
10. Unzip counts bytes written, not header sizes; skips `__MACOSX/` and `.DS_Store`; an encrypted zip is a
    sentence; never `extractall`.
11. Tokens are overbuilt: `LocalhostGuard` already stops other origins → `add` takes validated paths (as
    `POST /library/import/paths` does); no token store.
12. Reveal reuses `experiments.open_folder` (moved to one shared helper); 409 when there's no version.
13. Each add is a version and counts toward `keep_versions` → the summary says which version the add will
    prune (pinned and held ones never are).
