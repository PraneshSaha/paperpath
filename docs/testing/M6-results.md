# M6 results: remote runners and open problems

Run on 2026-12-10 by Claude in a **headed** browser (agent-browser, 1440×900, plus 390 and 1280 px for the
layout checks). The run started from an empty, throwaway `PAPERPATH_HOME` on port 7916, seeded with 60 past
days, using `scripts/scenarios/m6.sh` in the order `up S H R P N Q X L Z O down`. The SSH host was a
user-space sshd on 127.0.0.1. RunPod was the local fake API, whose pods are that sshd. Screenshots and the
raw results file are in `docs/testing/evidence/m6/`. Local paths in them read `$HOMEDIR`.

## Summary

| | Result |
|---|---|
| Scenario checks | **43 pass, 0 fail** in the final clean run (40 on the Fake planner and the fakes, 3 live) |
| pytest | 377 passed with `-m ""` (incl. perf). New: 20 remote unit tests (argument safety, quoting, relative folders, ssh error sentences, cost/budget/cap/deadline maths, pod names, `ssh_of`, the dev-only API override); 2 remote integration tests on a real sshd + the fake RunPod; 1 open-problems API test (mined at finalise and hidden, locked → unlocked, streamed turns, I'm done, assessment, reveal, +15 once, Extend) |
| vitest | 61 passed (3 new: money and durations, runner labels, the provisioning run summary) |
| Playwright | 10 passed (new `zzzz-open-problems`: locked → unlock → answer → challenge → reply → I'm done → rubric → reveal → Build a path → Today's 15 points) |
| ruff (check and format), mypy, tsc, agent definitions | clean; 17 agents valid (new: `open_problems`, `socratic`, `socratic_assess`) |
| Bundles (gzip) | Shell 99 KB (unchanged within noise). New lazy chunks: Open problems 3.3 KB, Runs 1.5 KB; Compute 4.4 KB, Implement 11.2 KB |

## Models in the run

| Agent | Provider · model | Runs | Tokens in / out | Avg duration |
|---|---|---|---|---|
| open_problems | Fake planner · planner | 1 (at finalise) | — | <1 s |
| socratic | Fake planner · planner | 3 (section Q) | — | <1 s |
| socratic_assess | Fake planner · planner | 2 | — | <1 s |
| socratic | Claude Code (routed to `socratic`, not default) · haiku | 2 (section O) | 5,840 / 1,833 | 7 s |

The live part made two calls on the subscription. No call went to RunPod.

## What the run showed

- **SSH.**
  - Testing an alias whose host key isn't known gave a sentence with the command to run
    (`ssh pp-unknown`), and nothing was accepted for you.
  - The real alias reported its OS, Python, `uv` version and free disk.
  - Choosing the host for an exercise listed what each run uploads.
  - The skeleton gave 0 / 6 on the host and the answer 6 / 6 (+4).
  - A run that sleeps was stopped in 2 s.
  - The app was stopped and restarted while a run was going on the host. It reattached from the stored
    log offset, and the run finished and was collected (6 passed).
- **RunPod (fake API).**
  - The key went to the keyring, and only `rp_f…_key` came back.
  - Run tests opened the confirmation before any pod existed: $0.17/h on an RTX A4000, 16 minutes at
    most (with about 15 for setup), at most $0.05, and $0.00 of $10 spent this month.
  - The pod was created as `paperpath-run-…` with `stopAt`, restart policy NEVER, terminate-on-exit and
    no volume. The tests passed on it, and it was terminated with its cost recorded.
  - With a $0.01 cap the confirmation refused, named the cap and said how to change it.
  - On the fake's pods, the real dead-man script ended one pod at its deadline and another after 3 s
    with no heartbeat.
  - The leftover-pod check terminated an orphaned `paperpath-run-…` pod and left `my-notebook` running.
- **Runs page.** It listed the local, SSH and RunPod runs with cost, and the month's spend. Its Stop
  ended a live run, which then read "stopped".
- **Open problems.**
  - Four sourced problems were mined at finalise and stayed hidden until the end.
  - The stage was locked ("5 of 5 spine papers still need their quiz — next: …") until the spine was done.
  - The opponent asked one question per turn, streamed in. After three exchanges and I'm done: 17 / 25
    with a reason per criterion, +15 points, then the reveal with the one problem the answer missed
    marked "you didn't raise this".
  - Today's legend showed Open problems 15.
- **Extend.** "Build a path for this problem" built a child path (a draft through the usual builder)
  linked both ways. "Go deeper on stage 1" built another.
- **Live opponent (haiku).**
  - First turn: it picked up the answer's doubt about real-time detection on phones, cited YOLO (2016)
    from the path, and asked which cost a single pass still can't afford on a phone.
  - Second turn: it accepted the stride argument, brought in Mask R-CNN's RoIAlign, and pushed on what
    that still can't fix for a 10-pixel object.
  - Both turns asked one question each.

## Bugs found by the run and fixed
| Found | Fix |
|---|---|
| Runs on a host with the default remote folder never started: "No such file or directory: .paperpath-remote/envs/…/bin/python" | A relative remote folder now always means `$HOME/<folder>`, so the env's python resolves after `cd` into the run folder (unit test added). The integration test used an absolute folder and missed it |
| "The run didn't start on pp-test: cat: wrapper.pid: No such file" on a busy machine | The start command waits up to 30 s for the pid file, then shows the end of the remote log |
| Submitting the first answer crashed the open-problems page ("Something went wrong") | Chrome's `scrollIntoView` returns a promise; an expression-bodied effect returned it and React called it as the cleanup. Effects now have block bodies (found by Playwright first) |
| `GET /runners` failed with HTTP 500 in the scenario server | The test keyring module wasn't importable from `paperpath serve`; the script sets `PYTHONPATH` |
| A stopped run read "0 / 0 tests" on the runs page | Stopped, time-limit and live runs show their status first |
| Restarting the server left three uncaught "Failed to fetch" errors on the Implement page | The run poll catches the failure; the next tick or the SSE reconnect retries |
| Test on an SSH host said only "Connected. No NVIDIA GPU found" | It now says what it found: OS, Python, `uv` version, free disk, GPUs |
| The assessment's reasons sat in grey boxes | The rubric's reason cells used a class name a different pattern already styled |
| With RunPod or an SSH host chosen, the spec still said exercises run "on your machine" (seen in the P4 screenshot) | The sentence names the runner: your machine, the host, or a rented RunPod machine |
| The SSH card said runs go "to a folder under your home directory"; the leftover-pods notice said "at start-up" after a manual check | Corrected copy |

## Reruns (script problems, not app problems)
- The first H and R passes ran on a server with the keyring import error above, and the runner menu
  helper matched a menu item's full text, including its hint, so runs went to Local. Fixed in the
  script.
- Re-running H against the same sshd let `pp-unknown` reuse `pp-test`'s live control connection (ssh
  shares one per address), so H2 "connected". A clean run tests `pp-unknown` first. The final run was
  from scratch.
- The first scenario passes created `~/.paperpath-remote` (30 MB: one env and four run folders) in the
  home folder of the Mac running the tests, because the test host is this Mac. Section H now gives the
  host a folder under the scratch directory. The folder was left in place: delete it yourself if you
  don't want it.
- The H2, H3, P1 and P8 screenshots were masked after the run: H2 by painting over the folder line,
  the others retaken on the same state with the folder replaced by `$HOMEDIR/envs`. The script now masks
  before every Compute screenshot.

## Known limits
- **Live RunPod hasn't been run.** Everything above ran against the fake API. Not yet checked on the
  real thing:
  - the real image's boot time and SSH port mapping;
  - whether `PUBLIC_KEY` still works when `args` replaces the image's start command;
  - billing granularity.
- The live opponent ran for two turns only (to keep the calls few). The grader stayed on the Fake
  planner.
- Mining read abstracts in this run (all four sources say "abstract"). Path PDFs were still downloading at finalise, so the
  limitations/future-work section path is covered by the code, not by this run.
- ssh shares one connection per address: two aliases for the same host, user and port share the first
  one's verified connection while it is open (5 minutes).
