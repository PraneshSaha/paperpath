# M0 acceptance run — results (2026-12-01)

**How it was run.**
- The scenarios in `M0-scenarios.md` were run by Claude through `scripts/scenarios/m0.sh`, in a visible
  Chrome window driven by agent-browser 0.45.0. Clicks, typing and selects are real input events;
  checks are page JS.
- The app ran on a fresh throwaway `PAPERPATH_HOME` with `PAPERPATH_DEV=1` and a file-backed test
  keyring, so it held fake values only and never touched the real Keychain.
- Screenshots are in `evidence/M0/`.

**Outcome:**
- 68 automated checks ran and 67 passed. The one failure (B9) was a real bug, fixed in this run, and
  its re-test is among the passes.
- A7 passed when checked by hand.
- **F3 is blocked by an outside service**: Semantic Scholar's keyless tier kept rate-limiting
  the build's searches until the retry budget ran out.
- No check passed only because it was skipped.

| area | checks | result |
|---|---|---|
| A shell, routing, security (A1–A7) | 15 automated + A7 by hand | pass. A7 (server restart with the tab open) was run by hand: the dot goes to "reconnecting", then back to "live" about 4 s after restart |
| B providers (B1–B13) | 27 (26 pass; B9 failed once, then fixed) | pass |
| C agent roles (C1–C4) | 7 | pass |
| D data sources (D1–D4) | 7 | pass |
| E agents (E1–E2) | 2 | pass |
| F Spike B and jobs | 4 (F1, F2 ×2, F4) pass; **F3 blocked** | F4: a build interrupted by a server stop resumed on its own after restart |
| G terminal | doctor, agents validate, 129 backend + 52 perf tests, 20 unit, 4 Playwright, ruff, mypy, tsc, build | all green |
| V layout at 390px | 6 screens | no sideways scroll |

## Bugs the run found (all fixed and re-tested)

| scenario | bug | fix |
|---|---|---|
| A2 | Placeholders named the wrong milestones (Today and Habit said M2; Compute didn't mention M6) | Labels now follow PLAN §16 |
| A3 | An unknown URL showed a bare "Not Found" | A not-found page inside the shell, with a link home |
| A7 | After a server restart, an open tab stayed on "reconnecting" forever and every call returned 403. The token is per launch, and the tab kept the old one | On a 403 or an SSE reconnect, the tab re-reads the token from `/` and retries once. On-screen data is refetched after a reconnect |
| B9 | Renaming a provider wiped its saved test result (the form always sends `model` and `base_url`) | The result is cleared only when the model, endpoint or key actually changes |
| B5/B7 | Test failures showed raw exception names (`ModelConnectionError: …`) | Plain sentences: "can't reach the provider…", "the provider rejected the API key", and so on |
| B8 | The dev fake provider always showed "limited", so the full-capability path couldn't be exercised without a real key | The dev-only fake now answers both probes |
| (layout) | Misaligned controls: mixed button, input and select heights; roles labels off their dropdowns; the agents list stretched; duplicated components | Design system: `docs/design/design-system.md` |

## Decisions applied during the run
- **Subscription providers.** Claude Code and Codex are kept, but never as the default, and always
  with a terms warning.
  - Anthropic's Agent SDK docs say third-party apps may not offer claude.ai login without approval;
    being open-source doesn't exempt PaperPath.
  - An API key is the recommended default.
  - Enforced in the API (422) and the registry. Rows saved before this rule are read as non-default.
  - Shown in the form, the provider card, role routing and doctor.

## Blocked: F3 (needs a Semantic Scholar API key)
- The resumed R-CNN build ran for about 6 minutes of backoff: 43 responses were 429 and 35 were 200.
- It then stopped with the intended message ("Semantic Scholar kept rate-limiting this build… An API
  key avoids this").
- To finish F3: set the key in Preferences → Data sources, then run `scripts/scenarios/m0.sh F3`.
  It builds R-CNN and checks that the spine runs R-CNN → Fast → Faster in year order.

## Known limits (not bugs, noted for M3)
- The Spike B dev view shows only the job it started in this tab. After a reload, a resumed job isn't
  shown, though it runs and is visible at `/api/jobs`. The real path view in M3 lists jobs.
- Codex couldn't be live-tested: this machine's Codex CLI is logged in with an API key.

## Re-running
```
# terminal 1: fresh throwaway server (see the env vars in the scratch serve.sh used for this run)
PAPERPATH_HOME=<tmp> PAPERPATH_DEV=1 PYTHON_KEYRING_BACKEND=<test keyring> uv run paperpath serve --port 7911
# terminal 2
export AB="agent-browser --session paperpath-m0 --headed" EVIDENCE=<dir> RESULTS=<file>
for s in A B C R D E F1 F4 F3; do scripts/scenarios/m0.sh $s; done   # R and F4 follow a server restart
```
