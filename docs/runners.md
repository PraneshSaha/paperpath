# Runners: where exercises run

An implementation exercise's tests and training runs go to a **runner**. Choose the default in
**Preferences → Compute**, and change it per exercise with the **Runner** menu on the Implement page.

| Runner | Good for | Cost |
|---|---|---|
| Local | Levels 1–2, small level-3 runs. CUDA, then Apple MPS, then CPU. | — |
| SSH | Your own GPU machine, a lab server, a cloud VM you already run | — |
| RunPod | A rented GPU for one level-3 training run | Per second, shown before it starts |

Every runner works the same way. Each run gets a fresh folder, the exercise's own Python environment,
a time limit and no API keys. Logs stream to the console tab. Results and TensorBoard files come back to
your machine. Stop always works.

## Local

Needs nothing beyond [`uv`](https://docs.astral.sh/uv/). Environments live in the data folder, one per
package set, shared between exercises. **Clean unused environments** in Preferences → Compute removes
any environment no exercise has used for 30 days.

## SSH

**On the host** you need:

- a POSIX shell, `python3` and `rsync`;
- [`uv`](https://docs.astral.sh/uv/) on the PATH (PaperPath never installs software on your machines);
- your public key in `~/.ssh/authorized_keys`.

**In PaperPath**, go to Preferences → Compute → SSH hosts → **Add host**:

- **Host**: a name from your `~/.ssh/config`, or an address. If the host is in your ssh config, its
  user, port, key and jump host are used as they are.
- **User**, **Port**, **Key file**: optional. Fill them in only if your ssh config doesn't already.
- **Remote folder**: where runs and environments go, `~/.paperpath-remote` by default.

Press **Test**. It connects, then reports the OS, Python, `uv`, any GPUs, and the free disk space.

PaperPath never asks for a password, and it never accepts an unknown host key for you. If Test says
"host key isn't known", run the `ssh` command it shows once in a terminal, check the fingerprint, and
accept it. Then press Test again.

**What happens on a run.** The first time an environment is needed, it is built on the host with
`uv` and kept under `envs/`. The exercise and its tests are copied with `rsync`. For level 3, the
dataset subset is copied once and reused. A small wrapper starts the run detached from the ssh session,
enforces the time limit, and records the exit state. If PaperPath restarts mid-run, it reattaches to
the run and keeps streaming its log.

## RunPod

1. Create an API key at runpod.io → Settings → API keys.
2. Paste it into Preferences → Compute → RunPod and press **Save**. It goes to your system keychain.
3. Press **Prices** to load the GPU list. Then choose a GPU, how many per run, secure or community
   cloud, a **budget per run** and a **monthly cap**.
4. On an exercise, choose **RunPod** from the Runner menu.

Each run opens a confirmation before anything is rented. It shows the live price per hour, the longest
the budget allows (including about 15 minutes to start the pod and install packages), the most the run
can cost, and what you've spent this month. A run is refused if it could take the month over the cap.

### The cost guard

A rented pod must never keep billing after you've stopped caring about it. Four things stop it:

1. **When the run ends** (pass, fail, Stop or time limit), the results are pulled and the pod is
   **terminated**, not just stopped. A stopped pod still bills for its disk. Termination is retried, and
   the run records its final cost.
2. **The budget deadline.** The pod is created with RunPod's own `stopAt` set to the time the budget
   runs out. It also has a restart policy of "never" and is set to terminate on exit, so it ends even
   if your computer is off.
3. **A dead-man switch.** The pod's main process is a small script that exits, ending the pod, if
   PaperPath stops checking on it for 15 minutes (a crash, a closed laptop, lost Wi-Fi). It also exits
   if a finished run's results go uncollected.
4. **Leftover-pod check.** At start-up, and from **Check for leftover pods**, PaperPath lists your pods
   and terminates any it created (named `paperpath-run-…`) that has no live run. Pods it didn't create
   are never touched.

The month's spend is the sum of finished runs' costs. RunPod's own billing page is the source of truth.

### What a pod receives

The same files an SSH host receives, plus PaperPath's own public key (generated in the data folder,
never your personal key), so it can connect. Your RunPod API key stays on your machine.

## Testing without a GPU or an account

Developers can run `paperpath dev fake-runpod` (with `PAPERPATH_DEV=1`). It is a stand-in for the RunPod
API whose "pods" are a local test sshd, used by the integration tests and scenario runs. It never
contacts RunPod.
