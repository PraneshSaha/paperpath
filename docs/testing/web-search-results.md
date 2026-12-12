# Path-builder search results

Run on 2026-12-12 by Claude in a **headed** browser (agent-browser, 1440×900) from an empty, throwaway
`PAPERPATH_HOME` on port 7917, with `scripts/scenarios/web.sh` in the order `up W O Z down`.
Screenshots and the raw results file are in `docs/testing/evidence/web/`.

## What changed

1. **The topic step searches before it answers** (every provider). `path_intent` v2 has
   `ScholarSearchTools`, capped at 6 calls:
   - `search_papers`: the database the path is built from (OpenAlex, or Semantic Scholar with a key);
   - `search_arxiv`;
   - `check_title`.

   The build log lists each search.
2. **A new step, "Search the web"**, runs only when the provider routed to the path builder has its own
   web search and Preferences → Data sources leaves it on (the default).
   - Providers with one: DeepSeek `deepseek-flash`, Anthropic and OpenAI API keys, and others that
     pydantic-ai's model profile reports.
   - `path_web_scout` returns paper names only.
   - The seeds step matches each name to a real record (arXiv id first, then exact title). Matches
     join as seeds, never anchors; misses are named and left out.
   - A failed search never fails the build.
   - When the step is skipped, the log says why.
3. **DeepSeek runs on pydantic-ai's `DeepSeekChatModel`.** The generic lookup gave it a plain
   OpenAI-compatible model that can't send DeepSeek's web tools.
4. **A provider without web search borrows one that has it** (added on 2026-12-12, after the first run).
   The web step uses the path builder's provider if it can search. Otherwise it uses the first other API
   provider you added that can, default first. Only the web step moves; every other step stays on the
   routed provider. Example: `deepseek-v4-pro` writes the path and `deepseek-flash` searches for it. The
   log reads "deepseek (deepseek-flash) searched the web for deepseek-pro (deepseek-v4-pro), which
   can't: …", and the card says the same.
5. **"Search with"** (Preferences → Data sources). Pick which provider runs the web search, or leave it on
   Automatic (rule 4). The list holds only providers that can search, and the API rejects any other.
   A choice that stops being valid (the provider was removed) falls back to Automatic. The log reads
   "… searched the web (your choice under Search with)". It never claims the routed provider can't
   search when you simply picked another.
6. **The web step answers in plain text.** DeepSeek rejects its web tools beside any other tool
   (including pydantic-ai's output tool) and beside any `response_format` other than `text`. The
   agent's output is `text`, its instructions give the JSON shape, and `parse_web_scout` finds and
   validates the object, keeping the good rows. The first version used pydantic-ai's prompted output.
   That sent `response_format: json_object`, and your first real build was rejected (see below).

## Summary

| | Result |
|---|---|
| Scenario checks | **16 pass, 0 fail** in the final clean run (rerun after the text-output fix) of `up W Z down`, with the fallback checks W9–W11 and the *Search with* checks W12–W14. The 2 live Ollama checks (O1, O2) pass from the first run; O wasn't repeated, because the topic step didn't change |
| pytest | 398 passed with `-m ""`, perf included (377 before). 20 new tests in `tests/backend/pathbuilder/test_web_search.py`, covering: *Search with* (your choice wins over Automatic; a stale or non-searching choice falls back; the API only accepts providers that can search); the router choosing a searching provider (your exact setup: pro routed, flash searches; none can → skip; default preferred), the fallback run going to that provider's model, the log naming who searched for whom; which providers search; DeepSeek's model class; the **exact DeepSeek request body** (only `{"type": "deepseek_web_search"}` in `tools`, no `json_schema` response format, no `web_search_options`); web search only on web runs, with prompted output and no other tools; the skip reasons; a skipped step isn't saved; a failed search doesn't fail the build; web finds become seeds, never anchors; arXiv id before title; untitled finds dropped |
| Path API tests | The build log asserts the topic step's search, the web step's 4 finds, "3 of 4 matched" and the ✗ line; the settings switch is saved |
| vitest | 66 passed (5 new: the card's status sentence in each case, including your choice) |
| Playwright | 10 passed (the paths spec checks the three new log lines) |
| ruff, mypy, tsc, agent definitions | clean; 18 agents valid (new: `path_web_scout`; `path_intent` is version 2) |

## Models in the run

| Agent | Provider · model | Runs | Tokens in / out | Duration |
|---|---|---|---|---|
| path_intent | Fake planner | 2 | — | <1 s |
| path_web_scout | Fake planner | 1 | — | <1 s |
| path_intent | **Ollama · qwen3.5:4b** (local) | 1 | 11,580 / 1,249 | 49 s |
| path_concepts | Ollama · qwen3.5:4b | 1 | 1,262 / 1,658 | 50 s |
| path_pedagogy | Ollama · qwen3.5:4b | 1 | failed (token limit, see below) | 78 s |

No call left the machine.

## What the run showed

- **Fallback.**
  - With Ollama routed, the card read "Ollama (qwen3.5:4b) builds the path but has no web search, so Fake
    planner (planner) runs the search".
  - Routed to a fake provider without web search, the build log read "Fake planner (planner) searched the
    web for Fake no-web (planner-no-web), which can't: 4 papers recommended".
  - The agent runs table showed the web scout on the Fake planner, and the topic, concept and pedagogy
    steps on the routed provider.
- **Data sources.** The card read "on · Fake planner" with "Fake planner (planner) can search the web",
  and the box was ticked. Turned off, it read "off" after a reload. Routed to Ollama, it read "on ·
  provider can't search" with "Ollama (qwen3.5:4b) has no web search, so this step is skipped".
- **The build log** (topic "R-CNN and how object detection got fast"):
  - Topic step: "searched 1×: OpenAlex: region-based object detection (6)".
  - Search the web: "Fake planner (planner) searched the web: 4 papers recommended", then the titles.
  - Resolve seed papers: "3 of 4 papers from the web matched in OpenAlex", three ✓ lines, then "✗ A field
    guide to imaginary detectors (no matching record; left out)".
  - The draft had 6 papers, and the made-up one wasn't among them.
- **Off.** "Skipped: web search is off in Preferences → Data sources. Seeds come from OpenAlex and
  arXiv." The build still finished, and the topic step still searched.
- **Live topic step (Ollama `qwen3.5:4b`, "diffusion models for image generation").** The model chose
  six searches on its own:
  - "diffusion models image generation" on arXiv and OpenAlex;
  - "diffusion probabilistic model image synthesis" on arXiv and OpenAlex;
  - "denoising diffusion probabilistic model DDPM" on arXiv and OpenAlex.

  From those it settled on the query "diffusion probabilistic model image synthesis", with denoising
  diffusion, DDPM and score-based generative modeling as other names. The web step said "Skipped: Ollama
  (qwen3.5:4b) can't search the web".

## Fixed during the run
| Found | Fix |
|---|---|
| A rebuild failed with "Incorrect number of bindings" | The step clean-up query had three placeholders written in by hand. It now has one per model step, so adding the web step can't break it again |
| A skipped web step would have been saved, so turning web search on later wouldn't take effect on Retry | Skipped and failed web steps aren't saved; only real finds are |
| The card's last sentence had no subject ("Searches arXiv and OpenAlex either way.") | Now "The path builder searches arXiv and OpenAlex either way." This changed after the first run's screenshots, and the intro sentence changed for the fallback after the second |

## Found by your first real build (2026-12-12)
| Found | Fix |
|---|---|
| The web step on `deepseek-flash` failed with HTTP 400: "response_format: only `text` is supported together with `deepseek_web_search`". The build went on without it, as designed. The topic step on `deepseek-v4-pro` ran 6 searches, and all 8 landmarks matched | The web step asks for plain text and parses it. The request test now checks that no `response_format` is sent at all; before, it only checked for "not `json_schema`", which is why it missed `json_object`. The `output_mode` field is gone (nothing else used it) |

## Reruns (script problems, not app problems)
- The first W pass read the path id from the URL, but the build page stays on `/paths/new`, so W5
  failed. W6 reloaded the page inside its own check, which drops the browser connection. W7 passing
  showed the switch had saved. Both checks were fixed, and the final run used a fresh home.

## Known limits
- **No live web search yet.** It needs your key. The DeepSeek request body is pinned by a test, but
  real search quality, latency and DeepSeek's thinking-mode "deep search" (up to ~20 searches per
  call) are untested. To try it: route the path builder to a DeepSeek provider with model
  `deepseek-flash`, build a path, and read the "Search the web" step.
- **Only `deepseek-flash` searches on DeepSeek.** `deepseek-v4-pro` has no web tools in DeepSeek's
  API. With both added, flash searches for pro.
- **The live Ollama build failed later, at the pedagogy step,** which this change doesn't touch. The
  4B thinking model hit Ollama's default output-token limit before answering. The offline world is
  object detection, so none of the diffusion landmarks matched either. Local models this small are
  better routed to Ask and hints than to the path builder.
- The topic step's searches cost a few more model calls per build (up to 6 tool calls). On Ollama
  4B that was 49 s.
