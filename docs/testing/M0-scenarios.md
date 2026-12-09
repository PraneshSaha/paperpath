# M0 acceptance scenarios (run by Claude in Chrome)

The user does not test by hand. Claude runs these against the real app in Chrome, then records
results in `M0-results.md`. Run setup:

- A fresh, throwaway `PAPERPATH_HOME`, with `PAPERPATH_DEV=1` and port 7911.
- A file-backed test keyring holding fake values only, never the real Keychain.
- Cases marked **(term)** run in the terminal.

Rules for the run:

- Fake keys never leave localhost. A fake S2 key is saved and removed but never tested. A fake API
  key is only ever sent to an unreachable localhost base URL.
- No OpenAlex email is set while a path build is running.

## A. Shell, routing, security
| id | scenario | expected |
|---|---|---|
| A1 | Open `/` on a fresh home | Shell with Today, Paths, Library, Review, Preferences, + New path and Now reading. Sidebar says "No AI provider yet". Live dot shows "live" |
| A2 | Visit every placeholder: Today, Paths, Library, Review, New path, Compute, Habit | Each shows a "Coming in M<n>" panel naming the right phase. No console errors |
| A3 | Visit an unknown URL, e.g. `/nope` | A not-found page with a way back, not a blank page |
| A4 | Reload deep links (`/preferences/roles`, `/paths/spike`) | Each renders directly (SPA fallback) |
| A5 | From the page, `fetch('/api/settings')` without the token; then with the token from the meta tag | 403 without the token, 200 with it |
| A6 | `fetch('/api/settings?t=<token>')` | 403: `?t=` is accepted only on events and files |
| A7 | Stop the server while the page is open, then start it again | Live dot leaves "live" while down and returns to "live" after the restart. Page recovers without a reload |

## B. AI providers
| id | scenario | expected |
|---|---|---|
| B1 | Providers on a fresh home | Empty state recommending an Anthropic API key. The add form pre-selects "API key (recommended…)" |
| B2 | Choose Claude Code in the form, then add it | Form shows the "Not recommended: subscription login" warning with a link to Anthropic's note, and has no default checkbox. Once added: a "subscription login" pill, **not** default, no "Make default" button. Callout and sidebar say "No default provider" |
| B3 | Test Claude Code | "connected in X s · tools + structured output OK" |
| B4 | Add Ollama: submit with an empty model, then pick `qwen3:1.7b` from the suggestions | Inline "Pick or type an Ollama model." error first. Then it's added; Test shows "limited" |
| B5 | Add Ollama with base URL `http://127.0.0.1:9` | Test shows a red failure with a readable reason, not a crash |
| B6 | Choose Codex | Same subscription warning. Also explains the API-key login and the fix (`codex logout && codex login`) |
| B7 | API key: submit with no model; then with a model but no key; then add OpenAI with fake key `sk-test-fake-0000` and base URL `http://127.0.0.1:9` | "Enter a model name.", then a key-required error. Then it's added and shows "key in OS keychain"; Test fails readably |
| B8 | Dev `test` provider (no key) | Added; Test shows "connected · tools + structured output OK" |
| B9 | Edit: rename the Ollama provider | Name changes; the saved test result stays |
| B10 | Edit: change Ollama's model | The saved test result is cleared, because it no longer applies |
| B11 | Make default on another provider | The default badge moves and the sidebar badge updates. A subscription provider never shows Make default; the API rejects it (422) |
| B12 | Remove the default provider | The next provider is promoted to default. Roles routed to the removed one fall back to Default |
| B13 | Restart the server | Providers, default, saved test results and has_key all survive |

## C. Agent roles (demo step 3)
| id | scenario | expected |
|---|---|---|
| C1 | Route reader_qa to Ollama (default = the API-key/test provider) | "Routing saved" toast, and a "limited" warning under reader_qa |
| C1b | Route socratic to Claude Code | Allowed; the subscription pill shows under that role |
| C2 | Route a role to a provider that has never been tested | "not tested" pill |
| C3 | Reload | Routing persists |
| C4 | Set the role back to Default | Saved; the warning goes away |

## D. Data sources
| id | scenario | expected |
|---|---|---|
| D1 | Fresh state | S2 "not set · keyless" and OpenAlex "not set". Test shows green, or amber if rate-limited, never red |
| D2 | Save fake S2 key `fake-s2-key-000000000000` (not tested) | Masked as `fake…0000`. Remove key returns it to keyless |
| D3 | Save email `notanemail` | Inline error; nothing saved |
| D4 | Save `test@example.org`, reload, then Remove | "set" persists across the reload; Remove clears it |

## E. Agents (demo step 4)
| id | scenario | expected |
|---|---|---|
| E1 | Agents tab | Four probes listed with versions; the selected one shows deps, output, capabilities and the rendered prompt |
| E2 | Open `probe_tools` | Its rendered instructions and user message are visible |

## F. Spike B and jobs (demo step 5)
| id | scenario | expected |
|---|---|---|
| F1 | Spike B with no S2 key | Keyless warning shown |
| F2 | Build, then Cancel within a few seconds | Live log lines appear; status becomes cancelled; Build is enabled again |
| F3 | Build R-CNN to completion | Live log by stage; status succeeded; quality checks; the spine includes R-CNN → Fast → Faster (→ Mask) R-CNN in year order, with score breakdowns. **Needs S2 to answer; keyless may be rate-limited** |
| F4 | Start a build, stop the server mid-build, restart | The job resumes on its own: running again, then finishes or fails with a readable reason |

## G. Terminal demo (step 6)
| id | scenario | expected |
|---|---|---|
| G1 **(term)** | `paperpath doctor --no-probe` | Lists each check, with a fix for each problem |
| G2 **(term)** | `paperpath agents validate` | OK |
| G3 **(term)** | `make test`, the perf suite, vitest, Playwright, ruff, mypy, tsc | All green |
