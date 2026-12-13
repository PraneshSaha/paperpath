# PaperPath — Architecture & Build Plan

> Status: **DRAFT v3** (Fable-reviewed, plus your first round of plan feedback), awaiting approval. Nothing gets built until this plan and the UI mock are approved.
> Licence: MIT · PyPI: `paperpath` · CLI: `paperpath serve`

PaperPath is a local-first, open-source app for building a paper-reading habit. You give it a topic
("R-CNN"), one or more papers, or a folder. It builds a **learning path**: a curriculum that starts
at the foundational work, moves through the state of the art, and ends with the open problems. The
path is built from the citation graph and a concept map. You read each paper in a full PDF reader
with highlights, notes and "ask about this", take a quiz at the end of each paper, do an
implementation exercise in PyTorch where the paper can be implemented, and keep a streak with an
adaptive daily goal.

---

## 0. Decisions captured from Q&A

| Area | Decision |
|---|---|
| Shell | Local web app: FastAPI backend + React SPA at `localhost`. |
| Frontend | React + TypeScript + Vite, Tailwind + shadcn/ui, pdf.js. |
| Storage | SQLite (single file under `~/.paperpath/`) + `sqlite-vec` for vectors. |
| PDFs | Managed library (`~/.paperpath/library/`) **plus** watched folders indexed in place. |
| AI backends (all in v1) | **API keys are the recommended default** (Anthropic, or any pydantic-ai provider), plus Ollama. Claude Code subscription (headless, via `claude-agent-sdk`) and Codex/ChatGPT subscription (`OpenAICodexModel`) remain available but are **never the default** and always show a terms warning: Anthropic's Agent SDK docs don't allow third-party apps to offer claude.ai login without approval *(decided 2026-12-01)*. **Headless only**: no listener mode. *(Changed after review, see §17.)* |
| Agent framework | **pydantic-ai** for every agent. |
| Paper context | **Agent tools only**: agents fetch what they need (`get_section`, `search_paper`, …). No pre-stuffed context. |
| Embeddings | Configurable, **local default** (fastembed / sentence-transformers). |
| Citations | Semantic Scholar is the primary source, with OpenAlex filling gaps. |
| PDF source | arXiv first, then an open-access fallback (CVF, publisher OA), then a metadata-only node you can upload a PDF to. |
| Path shape | A DAG with a recommended **spine**, side branches, and a final **open-problems** stage. |
| Path length | Depth preset (Quick ~5 / Standard ~10–12 / Deep ~20+). You edit the proposal before it is finalised. |
| Seed papers | **Anchor + expand**: your papers are fixed nodes. The agent walks back to the foundations and forward to the SOTA, and fills the gaps. |
| Ranking | A weighted, transparent score (relevance, citations, influence, coverage, centrality) followed by an LLM pass for pedagogical fit. The score breakdown is visible. |
| Concept map | An interactive concept graph, with per-concept mastery. |
| Open problems | You write your understanding of the open problems first. Then a **Socratic opponent agent** challenges your reasoning using the path's papers and related literature, judges your understanding against a rubric, and finally reveals the sourced open problems. |
| Annotations | Stored in the DB (the PDF is never mutated), with an **Export annotated PDF** option. |
| Reader extras | Highlight colours + tags, clickable citations, area/figure select → ask. Basic search, zoom and page navigation are table stakes. |
| Q&A UX | **Both**: a popover for a quick explanation, and an anchored side thread for follow-ups. Answers carry "required reading" chips. |
| Paper quiz | Mixed MCQ + short answer, graded by the agent with feedback. Misses go to spaced review. |
| Implementation quiz | Monaco editor in the app, a local runner, hidden pytest tests, and agent hints. |
| Implementability | Agent-classified (full / partial / theory-only), and you can override it. Exercises use **the dataset the paper actually reports**, trained on a **subset you choose**, with **TensorBoard** logging. |
| Compute | A pluggable `Runner` interface: Local, SSH, and **RunPod** in v1, with cost shown and confirmation required. |
| Streak | Composite **focus points**. The daily goal adapts to about **5% above your recent level**. Streak freezes and a heatmap. |
| Spaced review | FSRS scheduling. Cards come from missed quiz concepts and "confusing" highlights. |
| Observability | An in-app agent-run log. Optional Logfire, off by default. |
| PDF libraries | **pypdfium2 + pdfminer.six** for text and layout, **pikepdf** for annotated export. PyMuPDF was dropped because it is AGPL-3.0, which is incompatible with an MIT release. *(Review B8.)* |
| Build scope | **Everything is built**, in phases (§14). Each phase gets its own detailed plan in `docs/phases/M<n>.md`, approved before it starts. |
| Schema | Plain `.sql` files in **`/sql`**: forward-only migrations with a dialect split, plus a generated per-domain snapshot. The ORM only mirrors it. No Alembic (§10.1). |
| Agents & prompts | **Every agent is a YAML definition** in `agents/specs/` (a native pydantic-ai `AgentSpec`), built by one **agent factory** module. All prompts live there, with Handlebars templating and fixed namespaces (§3.5). |
| Versions | **pydantic-ai ≥ 2.73** (latest, re-verified), Python ≥ 3.12. |

---

## 1. High-level architecture

```
┌──────────────────────────── Browser (React SPA) ────────────────────────────┐
│ Home/Streak │ Path Builder │ Path View (spine+graphs) │ Reader │ Quiz │ Impl │
│        TanStack Query (REST)  +  EventSource (SSE: jobs, streaming answers)  │
└───────────────────────────────────────┬─────────────────────────────────────┘
                                        │ http://127.0.0.1:7878  (REST + SSE)
┌───────────────────────────────────────┴─────────────────────────────────────┐
│ FastAPI app (uvicorn, single process)                                       │
│  api/ routers ─┬─ services/ (domain logic, pure python, testable)           │
│                ├─ agents/  (pydantic-ai Agents + toolsets)                  │
│                ├─ llm/     (provider registry → pydantic-ai Model objects)  │
│                │            ├ native: Anthropic/OpenAI/Gemini/OpenRouter     │
│                │            ├ ollama: OpenAI-compatible endpoint             │
│                │            ├ codex:  pydantic-ai OpenAICodexModel (OAuth)   │
│                │            └ claude: ClaudeCodeModel ── claude-agent-sdk ── │
│                │                      in-process SDK MCP tools (stdio)       │
│                ├─ jobs/    persistent async job queue (path builds, parsing, │
│                │            downloads, impl runs) → progress over SSE        │
│                ├─ ingest/  arXiv, Semantic Scholar, OpenAlex, PDF parsing    │
│                ├─ runners/ Local │ SSH │ RunPod  (+ TensorBoard manager)      │
│                └─ db/      sql/ migrations runner, SQLModel mirror, vec  │
└──────────────┬──────────────────────────────┬───────────────────────────────┘
               │                              │
     ~/.paperpath/paperpath.db       ~/.paperpath/{library,datasets,envs,runs,cache}
```

**Principles**
1. **Local-first.** Everything lives in `~/.paperpath/` (configurable through `PAPERPATH_HOME`). Network calls go only to arXiv, S2, OpenAlex, the AI provider you chose, and the runner you chose.
2. **One agent definition, many backends.** Every agent is a pydantic-ai `Agent` with typed deps, typed output and a toolset. Backends only swap the `Model`.
3. **Deterministic where possible, LLM where valuable.** Retrieval, graph expansion and scoring are plain code. LLMs handle intent, concepts, pedagogy, grading and dialogue.
4. **Long work is a job.** Anything over about 2s (path build, PDF parse, dataset download, impl run) is a persisted job with SSE progress, and it resumes after a restart.
5. **Never mutate user files.** Watched-folder PDFs are read-only to us.

---

## 2. Directory structure

### 2.1 Repository (source tree)

```
paperpath/
├── pyproject.toml                    # uv-managed; hatchling; optional extras; ships built SPA in wheel
├── uv.lock
├── README.md  LICENSE (MIT)  CONTRIBUTING.md  CODE_OF_CONDUCT.md  CHANGELOG.md
├── Makefile                          # dev, test, lint, build-frontend, e2e
├── .github/
│   ├── workflows/ci.yml              # ruff, mypy, pytest, vitest, playwright, wheel build
│   ├── workflows/release.yml         # tag → build SPA → wheel → PyPI (only when user approves)
│   └── ISSUE_TEMPLATE/ PULL_REQUEST_TEMPLATE.md
├── sql/                              # canonical database schema as plain .sql (§10.1)
│   ├── README.md                     # SQL conventions: portable types, naming, dialect split
│   ├── migrations/                   # forward-only, numbered; the only thing that changes the DB
│   │   ├── 0001_init.sql             #   portable DDL (tables, FKs, indexes)
│   │   └── sqlite/0001_init.sql      #   SQLite-only part of the same step (FTS5, vec0, triggers)
│   ├── schema/                       # generated full snapshot, one file per domain, for reading/review
│   │   ├── 01_library.sql  02_concepts.sql  03_paths.sql  04_reading.sql  05_quiz_review.sql
│   │   ├── 06_impl.sql  07_habit.sql  08_system.sql
│   │   └── sqlite_extras.sql         #   FTS5 / vec0 / pragmas snapshot
│   └── seeds/dev_seed.sql            # sample R-CNN path data for dev and e2e tests
├── docs/
│   ├── PLAN.md                       # this file
│   ├── phases/                       # one detailed plan per phase, written and approved before it starts
│   ├── architecture/                 # one doc per subsystem (ai-layer, pathbuilder, reader, runners…)
│   ├── providers.md                  # setting up Claude Code / Codex / API keys / Ollama
│   └── runners.md                    # Local / SSH / RunPod setup, cost guard
│
├── backend/
│   └── paperpath/
│       ├── __init__.py  __main__.py
│       ├── cli.py                    # typer: serve | doctor | reindex | export | remind
│       ├── app.py                    # FastAPI factory, SPA static mount, lifespan (jobs, watchers, TB)
│       ├── config.py                 # pydantic-settings: PAPERPATH_HOME, port, rollover hour
│       ├── security.py               # host allowlist, origin check, per-launch header token
│       ├── db/
│       │   ├── models.py             # SQLModel classes MIRROR sql/ (never used to create tables)
│       │   ├── migrate.py            # runs sql/migrations/*.sql in order; schema_migrations table
│       │   ├── session.py            # WAL, writer lock, read pool
│       │   ├── vec.py                # sqlite-vec load + vec0 helpers
│       │   ├── fts.py                # FTS5 helpers (BM25)
│       │   └── conversations.py      # SqliteConversationStore (pydantic-ai ConversationStore)
│       ├── api/                      # thin routers → services
│       │   ├── library.py  papers.py  paths.py  annotations.py  qa.py  threads.py
│       │   ├── quiz.py  openproblems.py  impl.py  runs.py  datasets.py  review.py
│       │   ├── streak.py  activity.py  settings.py  providers.py  runners.py
│       │   ├── jobs.py  agent_runs.py
│       │   └── sse.py                # SSE response helpers, event envelopes
│       ├── services/                 # domain logic, no FastAPI imports
│       │   ├── library.py  annotations.py  export.py  paths.py  qa.py  quiz.py
│       │   ├── openproblems.py  impl.py  review.py  streak.py  mastery.py  secrets.py
│       ├── ingest/
│       │   ├── arxiv.py  s2.py  openalex.py  http.py (cache + rate limit)
│       │   ├── resolver.py  identify.py  pdf_fetch.py  pdf_parse.py  bib_link.py
│       │   ├── chunk.py  embed.py  watcher.py  grobid.py (optional)
│       ├── pathbuilder/
│       │   ├── pipeline.py           # orchestrates steps 1–11 as a resumable job
│       │   ├── intent.py  seeds.py  expand.py  score.py  select.py
│       │   ├── concepts.py  order.py  pedagogy.py  open_problems.py  implementability.py
│       ├── agents/                   # §3.5: ALL agents are YAML definitions built by one factory
│       │   ├── specs/                # ← every prompt and agent config lives here, nowhere else
│       │   │   ├── _fragments.yaml   #   shared prompt fragments (untrusted-content rule, citation style…)
│       │   │   ├── intent.yaml  concept.yaml  pedagogy.yaml  open_problems.yaml
│       │   │   ├── reader_qa.yaml  quiz_gen.yaml  quiz_grade.yaml  impl_author.yaml
│       │   │   ├── impl_hint.yaml  socratic.yaml
│       │   │   ├── fixtures/         #   sample deps per agent → `agents render` + snapshot tests
│       │   │   └── agent_definition.schema.json  # generated; gives YAML autocomplete in editors
│       │   ├── factory/
│       │   │   ├── definition.py     # AgentDefinition model (wraps pydantic-ai AgentSpec)
│       │   │   ├── loader.py         # load + validate all specs at startup; fragment resolution
│       │   │   ├── registry.py       # name → Python type registries: deps, outputs, capabilities
│       │   │   ├── factory.py        # AgentFactory.get(id) → Agent; .run(id, input) façade
│       │   │   └── render.py         # Handlebars rendering for user templates (same engine as pydantic-ai)
│       │   ├── deps.py               # Deps models, one per agent family (ReaderDeps, PathDeps, …)
│       │   ├── outputs.py            # output models (TopicSpec, PaperConcepts, Quiz, Grade, …)
│       │   ├── capabilities/         # custom pydantic-ai capabilities, referenced by name in YAML:
│       │   │                         #   PaperTools LibraryTools GraphTools ReadingRefs ImplTools
│       │   │                         #   DatasetTools OpenProblemTools ToolCallBudget UntrustedContent
│       │   └── tools/                # the tool functions those capabilities expose
│       ├── llm/
│       │   ├── registry.py           # providers + role routing → pydantic-ai Model
│       │   ├── claude_code.py        # ClaudeCodeModel (pydantic-ai Model on claude-agent-sdk)
│       │   ├── tool_bridge.py        # pydantic-ai tools → SDK MCP tools, limits, trace parts
│       │   ├── session.py            # resume/replay: history-prefix hashing
│       │   ├── codex.py              # OpenAICodexModel setup + login detection
│       │   ├── ollama.py  costs.py  capabilities.py
│       ├── jobs/
│       │   ├── queue.py  worker.py  registry.py   # job kinds → handlers; resume on boot
│       ├── runners/
│       │   ├── base.py  local.py  ssh.py  runpod.py  envs.py (uv venvs)  watchdog.py
│       │   ├── tensorboard.py        # spawn/proxy/kill TB
│       │   └── datasets/
│       │       ├── registry.py  torchvision.py  hf.py  url_archive.py  user_folder.py
│       ├── review/
│       │   └── fsrs.py
│       ├── templates/                # impl-exercise scaffolds (train.py w/ SummaryWriter, conftest)
│       └── static/                   # built SPA copied here at build time (gitignored)
│
├── frontend/
│   ├── package.json  vite.config.ts  tsconfig.json  tailwind.config.ts  index.html
│   └── src/
│       ├── main.tsx  app/ (router, providers, layout, theme)
│       ├── routes/                   # TanStack Router file routes
│       ├── features/
│       │   ├── home/                 # streak ring, heatmap, today, current path
│       │   ├── builder/              # topic/papers/folder input, build log, draft editor
│       │   ├── path/                 # spine DAG (React Flow), citation & concept graphs
│       │   ├── reader/               # pdf viewer, layers, selection menu, threads, popover
│       │   │   ├── pdf/ (PageCanvas, TextLayer, HighlightLayer, AreaTool, CitationHover)
│       │   │   └── panels/ (Threads, Notes, Concepts, PathContext)
│       │   ├── quiz/  openproblems/  impl/ (Monaco, tests, console, TB, hints, runner picker)
│       │   ├── review/  library/  settings/ (providers, routing, runners, ranking, habit)
│       │   └── runs/                 # agent-run log, impl runs
│       ├── components/ (shadcn/ui + shared)
│       ├── lib/ api.ts  sse.ts  queryClient.ts  hotkeys.ts  pdf.ts
│       └── styles/
│
└── tests/
    ├── backend/
    │   ├── unit/                     # score, select, order, streak goal, fsrs, anchoring
    │   ├── agents/                   # TestModel/FunctionModel agent tests
    │   ├── llm/                      # ClaudeCodeModel on recorded SDK message fixtures
    │   ├── integration/              # API + DB + jobs with respx-recorded S2/arXiv
    │   ├── perf/                     # DB gate: generator + registered hot queries + plan/FK assertions
    │   └── fixtures/ (pdfs/, http/, cli_streams/)
    ├── frontend/                     # vitest component tests
    └── e2e/                          # playwright: seeded DB → build path → read → ask → quiz
```

### 2.2 Runtime data directory (`~/.paperpath/`, override with `PAPERPATH_HOME`)

```
~/.paperpath/
├── paperpath.db  (+ -wal, -shm)     # SQLite: everything in §10
├── config.toml                       # non-secret settings mirror (port, home, rollover hour)
├── library/                          # managed PDFs
│   └── <paper_id>/paper.pdf          #   + paper.annotated.pdf exports
├── uploads/                          # manually uploaded PDFs for metadata-only nodes
├── attachments/<annotation_id>.png   # area-select crops
├── cache/
│   ├── http/                         # large raw responses (small ones live in http_cache table)
│   ├── models/                       # fastembed / sentence-transformers weights
│   └── cli/<run_id>/                 # empty temp cwd per Claude Code run (auto-cleaned by app)
├── datasets/<name>/<version>/        # raw dataset files
│   └── subsets/<subset_id>.json      #   index files, no copies
├── envs/<requirements_hash>/         # uv venvs for local runner
├── workspaces/<workspace_id>/        # user impl code (mirrors impl_workspaces.files) + hidden tests
├── runs/<run_id>/                    # stdout.log, pytest.json, tb/ (TensorBoard logdir), artifacts/
└── logs/paperpath.log                # rotating server log
```
Secrets (API keys, RunPod key, S2 key) are **not** in this tree. They live in the OS keyring.
Cleanup of `cache/cli/` and stale runs is done by the app through narrow, path-validated deletes
inside `PAPERPATH_HOME` only (never a recursive delete on a computed path).

---

## 3. AI layer

### 3.1 Provider registry (`llm/registry.py`)

```python
class ProviderConfig(BaseModel):
    id: str; kind: Literal["claude_code","codex","api","ollama"]
    provider: str | None         # kind="api": ANY pydantic-ai provider id (anthropic, openai, xai, google, groq…)
    model: str | None            # e.g. "claude-sonnet-5-5", "gpt-5", "qwen3:14b"
    base_url: str | None         # ollama / openrouter
    secret_ref: str | None       # keyring key; never stored in DB
    supports_vision: bool; supports_streaming: bool

def get_model(role: AgentRole) -> pydantic_ai.models.Model
```

**Role routing.** You can map roles to providers, for example `path_builder → claude_code`,
`reader_qa → ollama:qwen3`, `grader → anthropic`. Every role falls back to a single default.

| Kind | pydantic-ai model |
|---|---|
| api (any vendor) | **Generic:** `infer_provider_class(provider)(api_key, base_url)` + `infer_model("provider:model")`. Every pydantic-ai provider works (Anthropic, OpenAI, xAI, Google, DeepSeek, OpenRouter, Groq, Mistral, …, plus OpenAI-compatible with a custom base URL). The UI dropdown is generated from pydantic-ai's registry. Bundled SDKs: anthropic, openai, google, xai |
| ollama | `OpenAIChatModel` with `OllamaProvider(base_url=…)`, plus local model listing |
| codex (ChatGPT subscription) | **Built-in `OpenAICodexModel`** + `openai-codex` provider. It reads the OAuth tokens that `codex login` writes to `~/.codex/auth.json` (verified in pydantic-ai-slim 2.54.0 source). This is the normal pydantic-ai loop: tools run in our process, so no bridge is needed and no shell is exposed. |
| claude_code (Claude subscription) | **Custom `ClaudeCodeModel`** (below), built on `claude-agent-sdk`, which drives the installed `claude` CLI headlessly |

### 3.2 Claude Code-backed model: the key design piece

pydantic-ai's normal loop is `model returns a tool call → pydantic-ai runs the tool → model
continues`. Claude Code runs **its own** agent loop, so for this one provider we invert the
relationship. This is the riskiest component, and it is the **M0 spike**, with kill criteria below.

**Transport:** `claude-agent-sdk`'s `ClaudeSDKClient` with an **in-process SDK MCP server**
(`create_sdk_mcp_server`). Tool calls travel over the CLI's stdio control channel back into our
Python process. This means **no HTTP `/mcp` endpoint, no run tokens in URLs, no re-entrant HTTP
into our own server, and no port exposure**. The SDK manages the subprocess, stream parsing and
stderr draining.

**Lockdown options** (verified against claude 2.1.331 `--help` by the reviewer):
`tools=[]` (built-ins *removed*, not just un-approved, so a prompt-injected PDF cannot reach
Bash/Read/WebFetch), only `mcp__paperpath__*` allowed, `setting_sources=[]` (ignore the user's
CLAUDE.md, hooks and plugins), permission prompts off, an empty temp `cwd`, and
`include_partial_messages=True` for text deltas. **Not** `--bare`, because it forces
`ANTHROPIC_API_KEY` and breaks subscription auth.

**Mapping onto pydantic-ai's `Model` interface:**
1. **Output mode = native.** `ClaudeCodeModel.profile` sets `default_structured_output_mode='native'`
   and `supports_json_schema_output=True`. We pass `params.output_object.json_schema` as the SDK's
   output schema and return the JSON as a **`TextPart`**. pydantic-ai then validates it, and on
   failure sends a `RetryPromptPart` on the next `request()`, so validators and retries keep working.
   Agents with **text** output (ReaderQA, Socratic turns) get no schema. All output models avoid
   `dict[str, X]` (strict schemas reject it) and use `list[KeyValue]` instead.
2. **Tools.** `params.function_tools` are wrapped as SDK MCP tools. Each wrapper calls the real
   pydantic-ai tool with the current `RunContext` (from `get_current_run_context()`) and **enforces
   our own limits**: max tool calls per run, a per-tool timeout, and `ModelRetry` converted into a
   tool error message. This is needed because pydantic-ai's `usage_limits` cannot see tools run
   inside the CLI. Calls and returns are recorded as `NativeToolCallPart` / `NativeToolReturnPart` in
   the response, so traces and the run log stay complete.
3. **Statelessness and resume.** `Model.request()` receives the full history every time. We store
   `{session_id, history_prefix_hash}` in `ModelResponse.provider_details`. On the next call, if
   the hash of the history prefix matches, we **resume** that CLI session (with `fork_session` on
   validation retries). Otherwise we **replay** the serialised history as the prompt. Dynamic
   instructions are always re-sent in the user turn, because the CLI snapshots the system prompt on
   resume.
4. **Thread persistence.** Q&A threads and Socratic sessions are pydantic-ai **conversations**,
   stored through our `SqliteConversationStore`. That class implements pydantic-ai 2.73's
   `ConversationStore` interface (`read_record`, `write_record`, `read_entry`, …), which keeps each
   message once in a linked log and supports branch and fork. A follow-up therefore continues
   correctly on *any* provider, including after you switch providers.
5. **Streaming.** `request_stream` maps partial-message text deltas to pydantic-ai stream events,
   so `agent.run_stream` drives SSE the same way for every provider.
6. **Ops guards.** A global semaphore (default 2) caps concurrent Claude Code runs, cancel and
   timeout kill the subprocess tree, and usage is read from the SDK result message.

**M0 kill criteria:** if, on the golden test agents, tool round-trips, native output with retries,
or streaming fail more than 5% of runs, Claude Code falls back to "our code pre-fetches tool results,
then a single structured call with no tools". It remains a supported backend with reduced agency.

**Images (area select):** for native, Codex and Claude providers, a `BinaryContent` image part
(the SDK accepts image content blocks in the user message). For Ollama, only if the model supports
vision; otherwise the UI disables area-ask and says why.

### 3.3 Agents (all pydantic-ai, all defined in YAML; see §3.5)

The table lists what each agent *is*. **How** they are defined (prompts, toolsets, limits, model
role) lives entirely in `agents/specs/<id>.yaml` and is built by the agent factory (§3.5). There is
no hand-written `Agent(...)` call anywhere in the codebase.

All agents share `Deps` (`db session factory`, `embedder`, `s2 client`, `paper_id?`, `path_id?`,
`user_profile`, `emit(event)` for progress). Tools live in reusable `FunctionToolset`s.

| Agent | Output type | Toolsets | Used by |
|---|---|---|---|
| `IntentAgent` | `TopicSpec{core_query, aliases[], subtopics[], landmark_titles[], arxiv_cats[], scope_notes}` | `graph.search_s2`, `graph.search_arxiv` | Path builder step 1 |
| `ConceptAgent` | `PaperConcepts{introduces[], uses[], improves[], evidence}` (batched over N papers) | `paper.*` | Path builder step 6, ingest |
| `PedagogyAgent` | `PathPlan{stages[], node_rationale{}, focus_points{}, bridges[], branches[]}` | `graph.*`, `paper.get_abstract` | Path builder step 8 |
| `OpenProblemsMiner` | `OpenProblems{items[{statement, sources[], attacked_by[]}]}` | `paper.*`, `graph.*` | Path builder step 9 |
| `ImplementabilityAgent` | `Implementability{level, component, dataset{name, source, reported_in}, rationale}` | `paper.*` | Path builder, per node |
| `ReaderQAAgent` | streamed markdown + reading refs collected through the `cite_reading` tool | `paper.*`, `library.*`, `graph.*`, `reading.cite_reading` | Reader popover/thread |
| `QuizGenAgent` | `Quiz{questions[MCQ\|Short{prompt, options?, key, rubric, concept, page}]}` | `paper.*` | End-of-paper |
| `QuizGradeAgent` | `Grade{score 0–1, feedback, misconception?, page_refs[]}` | `paper.get_section` | Short answers |
| `ImplAuthorAgent` | `Exercise{spec_md, files{}, tests{}, solution{}, requirements[], dataset_spec, levels[]}` | `paper.*`, `datasets.lookup` | Impl quiz |
| `ImplHintAgent` | `Hint{level, text, points_to_line?}` | `impl.read_user_code`, `impl.read_test_output`, `paper.*` | Impl quiz |
| `SocraticAgent` | streamed turn + `Assessment{rubric_scores{}, verdict, missed[], misconceptions[]}` at the end | `paper.*`, `graph.*`, `openproblems.get_sourced` | Open-problems stage |

**Core tool catalogue** (these are the functions behind "agent tools only"):
- `paper.get_outline(paper_id)`, `paper.get_section(paper_id, section)`, `paper.search_paper(paper_id, query, k)` (vector + BM25 hybrid over chunks), `paper.get_page_text(paper_id, page)`, `paper.get_reference(paper_id, marker)`, `paper.get_abstract(paper_id)`, `paper.get_figure_caption(...)`
- `library.search(query)` (your papers), `library.get_annotations(paper_id)`
- `graph.search_s2(query)`, `graph.search_arxiv(query)`, `graph.get_references(id)`, `graph.get_citations(id, sort, limit)`, `graph.get_paper(id)`, `graph.get_concept(id)`, `graph.path_context(path_id)` (what you have already read and mastered)
- `reading.cite_reading(kind: section|paper|concept, target, reason)` collects "required reading" chips during a Q&A answer.

**Guardrails:** each agent has `max tool calls` and `usage_limits`, enforced in the tool bridge for Claude Code (§3.2). S2 calls go through a cached, rate-limited client. All agent runs are recorded in `agent_runs`. Output models use `list[KeyValue]`, never `dict` (strict JSON schema), so `node_rationale{}`, `files{}` and `rubric_scores{}` above are lists in code. Tool outputs are treated as **untrusted data** (paper text can contain prompt injection). No agent has file, shell or web tools beyond the catalogue above.

### 3.4 Concurrency rules (the review's hang risks)
- **One uvicorn worker, no `--reload` in production.** Jobs and the in-memory run state assume a single process.
- **Never hold the DB writer lock across an `await` on an agent or network call.** Tools that write (e.g. `cite_reading`) take the lock only briefly.
- CPU-heavy work (PDF parsing, embedding) runs in a `ProcessPoolExecutor`, never on the event loop, so SSE and tool calls stay responsive.
- Every subprocess (Claude CLI, pytest, TensorBoard, rsync) has a timeout, kill-on-cancel of the whole process group, and drained stdout/stderr.

### 3.5 Agent factory & config-driven agent definitions

**Research basis: pydantic-ai 2.73.0** (the latest release, 2026-11-24; I checked its source,
not just the docs). pydantic-ai now has a first-class declarative path, so the factory is a thin
layer on top of it rather than a parallel system:

| pydantic-ai feature | What it gives us |
|---|---|
| `AgentSpec` + `Agent.from_spec()` / `Agent.from_file()` | Agents defined in YAML/JSON: `name`, `description`, `instructions` (one string or a list), `model_settings`, `retries`, `tool_timeout`, `end_strategy`, `metadata`, `capabilities` |
| `TemplateStr` (Handlebars, via `pydantic-handlebars`) | `{{var}}` templates in instructions are **compiled and type-checked against `deps_type` when the agent is built**, so a typo like `{{paper.titel}}` fails at startup, not mid-run |
| **Capabilities** (named, composable units that add toolsets, instructions, model settings, tool preparation and hooks) | Referenced **by class name** in YAML. Custom ones are registered via `custom_capability_types`. Built-ins we use: `Thinking`, `Caching`, `RetryOnModelErrors`, `ModelFallback`, `FileUnderstanding`, `Instrumentation` |
| Raw toolsets are *not* spec-serialisable (the `Toolset` capability opts out) | So **each of our toolsets is wrapped in a named custom capability** (`PaperTools`, `GraphTools`, …), which makes the YAML fully declarative |
| `agent.run(model=…)` per run | Role routing (Preferences → Agent roles) changes the model **without rebuilding agents** |
| `AgentSpec.to_file()` emits a JSON Schema | `# yaml-language-server: $schema=…` gives autocomplete and validation in VS Code and other editors |
| `ConversationStore` | Persistent multi-turn threads (§3.2 item 4) |

#### Definition format: one YAML file per agent, all in `agents/specs/`
Each file **is a valid pydantic-ai `AgentSpec`**. PaperPath-specific settings live under
`metadata.paperpath`, so we never fork the spec format. That block is validated by our own
`PaperPathMeta` Pydantic model. Example:

```yaml
# yaml-language-server: $schema=./agent_definition.schema.json
name: reader_qa
description: Answers a question about a passage the learner selected and cites required reading.
instructions:
  - |
    <role>
    You are a patient research tutor. {{learner.name}} is reading "{{paper.title}}" ({{paper.year}}).
    </role>
    <context>
    {{#if path}}They are on the path "{{path.title}}", stage "{{path.stage_title}}".
    Already read: {{#each path.read_papers}}{{this}}{{#unless @last}}, {{/unless}}{{/each}}.{{/if}}
    Concepts they are weak on: {{#each learner.weak_concepts}}{{this}}{{#unless @last}}, {{/unless}}{{/each}}.
    </context>
    <task>
    Answer the question about the passage. Ground every claim in the paper: use the tools to read the
    section or follow a reference. When understanding needs earlier reading, call cite_reading.
    </task>
    <rules>
    - At most {{limits.word_budget}} words{{#if anchor.is_popover}}, and at most 3 sentences{{/if}}.
    - Intuition first, then the precise mechanism.
    </rules>
model_settings: {temperature: 0.2, max_tokens: 1200}
retries: 2
tool_timeout: 20
capabilities:
  - PaperTools
  - GraphTools: {max_results: 5}
  - ReadingRefs
  - ToolCallBudget: {max_calls: 12}
  - RetryOnModelErrors
  - Caching
  - FileUnderstanding            # describes area-select images for models without vision
metadata:
  paperpath:
    version: 3                   # bump on ANY prompt change; recorded in agent_runs
    role: reader_qa              # → provider via role routing
    deps: ReaderDeps             # registry key → agents/deps.py
    output: text                 # "text", or a model name from agents/outputs.py (e.g. Quiz)
    fragments: [untrusted_content, reading_refs_style]   # from _fragments.yaml, appended in order
    conversation: thread         # persist turns in the ConversationStore, keyed by thread id
    stream: true
    user_template: |
      <passage page="{{anchor.page}}">{{anchor.quote}}</passage>
      <surrounding>{{anchor.context}}</surrounding>
      <question>{{input.question}}</question>
    limits: {word_budget: 220, request_limit: 15}
```
Exact arguments for the built-in capabilities (e.g. `FileUnderstanding`'s describer model) are
finalised against the 2.73 docs in Phase 0.

#### Templating nomenclature (defined once, enforced by the linter)
1. **One engine: Handlebars**, pydantic-ai's native `TemplateStr`. No f-strings, Jinja or `str.format` for any prompt text anywhere in the code.
2. **One render context.** Every `Deps` model inherits `BaseDeps`, and *both* `instructions` (rendered by pydantic-ai) and `user_template` (rendered by the factory with the same engine) render against the **same deps object**. A variable therefore has exactly one name everywhere.
3. **Fixed top-level namespaces** (singular nouns), used only with these meanings:

   | Namespace | Holds | Example |
   |---|---|---|
   | `learner.*` | profile and progress | `learner.name`, `learner.weak_concepts` |
   | `path.*` | the current learning path | `path.title`, `path.stage_title`, `path.read_papers` |
   | `paper.*` | the current paper | `paper.title`, `paper.year`, `paper.section_titles` |
   | `anchor.*` | the reader selection | `anchor.page`, `anchor.quote`, `anchor.context`, `anchor.is_popover` |
   | `topic.*` | path-builder topic spec | `topic.core_query`, `topic.subtopics` |
   | `quiz.*` / `exercise.*` / `debate.*` | the task's own object | `quiz.question`, `exercise.level`, `debate.turn` |
   | `input.*` | what you typed this call | `input.question`, `input.answer`, `input.code` |
   | `limits.*` | numbers from the definition's `limits` | `limits.word_budget`, `limits.max_questions` |
4. **Naming:** `snake_case`; lists are plural (`read_papers`); booleans are `is_*` / `has_*`; there are no abbreviations.
5. **Allowed constructs:** `{{var}}`, `{{#if}}`/`{{else}}`/`{{/if}}`, `{{#unless}}`, `{{#each}}` with `{{this}}`, `{{@index}}` and `{{@last}}`. **No custom helpers**: anything computed is computed in Python into a deps field.
6. **Prompt structure tags,** the same in every agent: `<role>`, `<context>`, `<task>`, `<rules>`, `<output>` in instructions, and data tags (`<passage>`, `<question>`, `<paper_excerpt>`, …) in user templates.
7. **Untrusted text** (paper content, tool results, your free text) goes **only** in `user_template` data tags or tool results, never into `instructions`. The `untrusted_content` fragment tells the model to treat tagged content as data.
8. **Escaping:** prompts are not HTML, so the factory renders with HTML-escaping off. This is verified in a Phase 0 test.
9. **Fragments:** `_fragments.yaml` holds named, reusable instruction blocks (`untrusted_content`, `reading_refs_style`, `grading_rubric_format`, `socratic_stance`, …). Keys are `snake_case`, fragments use the same namespaces, and they are listed per agent in `fragments:`.

#### Factory module (`agents/factory/`)
```python
class AgentFactory:
    def __init__(self, specs_dir: Path, types: TypeRegistry, models: ModelRouter,
                 conversations: ConversationStore, recorder: AgentRunRecorder): ...
    def load_all(self) -> list[AgentDefinition]       # at startup: parse + validate every spec; fail fast
    def get(self, agent_id: str) -> Agent              # built once via Agent.from_spec, then cached
    async def run(self, agent_id: str, deps: BaseDeps, *, conversation_id: str | None = None
                  ) -> AgentRunResult                  # resolves model, renders user_template, records run
    def run_stream(self, agent_id: str, deps: BaseDeps, **kw) -> AsyncContextManager[StreamedRunResult]
    def render_preview(self, agent_id: str, fixture: str) -> RenderedPrompt   # for review / CLI
```
**Build steps for `get()`:**
1. Load the YAML and validate it as `AgentSpec` plus `PaperPathMeta`.
2. Resolve `deps` and `output` through the `TypeRegistry`, and **reject output models with `dict` fields** (strict-schema rule).
3. Append the `fragments` to `instructions`.
4. `Agent.from_spec(spec, deps_type=…, output_type=…, custom_capability_types=CUSTOM_CAPS, defer_model_check=True)`. This compiles every template against the deps type.

**Each `run()`:**
- The model comes from `ModelRouter.for_role(meta.role)`.
- `user_template` is rendered against the deps.
- `UsageLimits` come from `meta.limits`.
- The conversation is loaded and saved through the store when `meta.conversation` is set.
- Progress events go to the SSE bus.
- An `agent_runs` row records the agent id, version, provider, model, usage and trace.

Feature code only ever calls `factory.run("quiz_gen", deps)`.

**Custom capabilities** (`agents/capabilities/`, each a small class):
- `PaperTools`, `LibraryTools`, `GraphTools`, `ReadingRefs`, `ImplTools`, `DatasetTools` and `OpenProblemTools` each expose a `FunctionToolset`, and take YAML args such as `max_results`.
- `ToolCallBudget(max_calls)` is enforced in tool preparation and hooks, and the Claude Code tool bridge honours the same budget.
- `UntrustedContent` wraps tool returns in data tags and adds its instruction fragment.

#### Review & quality tooling
- **`paperpath agents list`** shows id, version, role, output and capabilities. **`paperpath agents render <id> --fixture <name>`** prints the exact final prompt (instructions + fragments + user message) for review.
- **`paperpath agents validate`** runs at startup and in CI. It checks the schema, compiles templates against the deps types, confirms every name resolves, confirms there are no `dict` outputs and no unused fragments, and checks that **a changed prompt hash comes with a `version` bump**.
- **Fixtures:** `agents/specs/fixtures/<id>.yaml` holds sample deps per agent. Every fixture is rendered in tests and checked for completeness (nothing left unrendered, the declared fragments in order, no empty data tags). Whole-prompt snapshots were dropped on 2026-12-13: the prompt-hash/version check already catches a changed prompt, and `paperpath agents render` shows the exact text for review.
- Behaviour tests use pydantic-ai `TestModel` / `FunctionModel`, and prompt-quality evals run on the golden topics (Phase 3).

---

## 4. Ingest & paper processing

### 4.1 Sources
- **arXiv** (`ingest/arxiv.py`): the Atom API for search and metadata, and `export.arxiv.org/pdf/<id>` for downloads. Requests are throttled to arXiv's guidance (1 req/3 s, single connection).
- **Semantic Scholar** (`ingest/s2.py`): the Graph API (`/paper/search`, `/paper/{id}`, `/references`, `/citations`, `/paper/batch`). Fields: `externalIds, title, abstract, year, venue, citationCount, influentialCitationCount, tldr, openAccessPdf, embedding.specter_v2`. `embedding.specter_v2` and `tldr` are returned on `/paper/search` (verified by the reviewer). Graph walks use `/paper/batch` (up to 500 IDs, with `references.paperId`) instead of one call per paper. An optional API key is stored in the keyring. Keys are granted by application form, not instantly, and **keyless use is degraded**: the shared pool returned 429 on 4 of 4 attempts in review. Responses go through an httpx client with a token bucket, retry/backoff, and the `http_cache` table (TTL 7 days for metadata, 1 day for citations).
- **OpenAlex** (`ingest/openalex.py`): a **co-primary** source, not just a fallback. It is used for **forward citations sorted by count** (`filter=cites:W…&sort=cited_by_count:desc`, because S2 `/citations` ignores `sort` and caps at offset 10 000), missing IDs, OA locations, and topic tags. It uses the polite pool with a `mailto` you configure.
- **Resolver** (`ingest/resolver.py`): an identity merge across arXiv ID, DOI, S2 ID, OpenAlex ID and normalised title+year. It is used whenever a PDF is imported or a reference is followed.
- **PDF fetch** order: arXiv → S2 `openAccessPdf` → OpenAlex `best_oa_location` → *metadata-only* node with an **Upload PDF** action.

### 4.2 Local PDFs and watched folders
- **Import** a single file, a multi-select, or a folder. Watched folders use `watchfiles`, and a hash (sha256) de-duplicates files.
- **Identification**: (1) arXiv ID in the filename or first page, (2) DOI in the text, (3) title extracted from the first-page font-size heuristic, then S2 `/paper/search/match`. If confidence is low, the UI asks "Is this ⟨title⟩?".

### 4.3 Parsing (`ingest/pdf_parse.py`)
- **pdfminer.six** (layout analysis) extracts per-page text spans with bboxes and font info, with **pypdfium2** for fast page text, link annotations and rendering. Both are MIT/BSD/Apache-compatible. **Backend text is canonical:** the frontend sends selection *rects*, and the backend resolves them to words, so offsets never depend on pdf.js's different text extraction.
- **Sections** come from the PDF outline when present; otherwise a heading heuristic (font size and weight, numbering pattern `^\d+(\.\d+)*\s`).
- **Bibliography linking** (`bib_link.py`): (a) internal PDF link annotations (present in hyperref arXiv PDFs, rare in older foundational papers) map `[12]` to a destination in the bibliography, (b) a regex over the References section maps **numeric** markers to entries, (c) entries are matched to the S2 reference list by fuzzy title. Author-year styles ("Girshick et al., 2014") are best-effort in v0.1. The output is `bib_entries` with `resolved_paper_id`, which powers clickable citations.
- **Optional GROBID** (Docker) can be enabled in Settings for higher-quality structure.
- **Chunking**: section-aware, about 400 tokens with 15% overlap. Each chunk keeps its `page` and `char_start/end` so answers can deep-link.
- **Embeddings** (`embed.py`): by default `fastembed` with `BAAI/bge-small-en-v1.5` (384-d, CPU, about 100 MB). Paper-level relevance uses S2's **SPECTER2** vectors when available, which saves computing them. Configurable: Ollama `nomic-embed-text`, OpenAI, Voyage. Each vector table records `embed_model` so a model switch triggers a re-embed job.

---

## 5. Path builder pipeline (`pathbuilder/`)

Runs as a `path_build` job. Every step emits progress events (shown as a live "build log" in the UI)
and persists intermediate results, so it is resumable and debuggable.

| # | Step | How | Output |
|---|---|---|---|
| 1 | **Intent** | Text input: `IntentAgent` produces a `TopicSpec`, after searching the build's own sources with `ScholarSearchTools` (`search_papers`, `search_arxiv`, `check_title`; ≤6 calls), so the query uses the field's words and the landmarks are checked to exist. Paper or folder input: ingest the papers, then `ConceptAgent` on the seeds; the shared concepts plus seed titles form the TopicSpec. | `TopicSpec`, `anchor_paper_ids` |
| 1b | **Web search** (optional) | Only when a provider has its own web search (pydantic-ai's native `WebSearchTool`: DeepSeek `deepseek-flash`, Anthropic, OpenAI, …) and Preferences → Data sources leaves it on (the default). The provider routed to the path builder searches if it can; otherwise the first other API provider you added that can (default first) runs this step only, and the log says it searched for the routed one. `path_web_scout` searches for the papers people recommend for the topic (reading lists, syllabi, surveys, recent work) and returns titles (plus arXiv id / DOI when seen). Text output, parsed as JSON (`parse_web_scout`), because DeepSeek rejects its web tools beside any other tool and beside any `response_format` but `text`. A failed search never fails the build. Skipped otherwise, with the reason in the build log. | `web_papers` (names only) |
| 2 | **Seed resolution** | Landmark titles go to S2 `search/match`, plus the top hits of S2 and arXiv search on `core_query`/aliases. Web finds are matched to real records (arXiv id first, then exact title) and join as **seeds, never anchors**; unmatched ones are named in the log and left out. | ~10–30 seed IDs |
| 3 | **Graph expansion** | **Backward:** references via `/paper/batch` (2 hops, hop 2 capped to the top ~40 papers), keeping influential refs or refs cited by ≥2 pool papers. **Forward:** OpenAlex `cites:` sorted by `cited_by_count`, plus S2 `/paper/search/bulk?sort=citationCount:desc` with a year filter for the last 24 months. **Surveys:** a search for "survey/review + topic". Pool cap ~300. | candidate pool + induced citation subgraph |
| 4 | **Scoring** | See 5.1. Uses only what exists at this point: SPECTER2 vectors, citation counts and the pool graph. | `score_breakdown` per candidate |
| 5 | **Selection** | Greedy MMR over SPECTER2 vectors, with diversity measured against the TopicSpec **subtopics** (no concepts exist yet), up to the depth budget. **Anchors are always kept.** Two **quotas**: ≥1 foundational (high in-pool PageRank, oldest quartile), and a **frontier quota** (last 18 months) scored separately by relevance + citation *velocity*, because new papers score near zero on citations, influence and centrality. | selected set S |
| 6 | **Concept map** | One batched, **non-agentic** `ConceptAgent` call over S, using **abstract + TLDR** (no PDFs are downloaded yet) → concepts with `introduces/uses/improves`. Canonicalisation: embed concept names, cluster at cos > 0.85, then an LLM merge pass. Prerequisite edges: concept A → B if a paper introducing B *uses* A. Refined later from full text when each PDF is parsed. | `concepts`, `paper_concepts`, `concept_edges` |
| 7 | **Ordering** | Build a prerequisite DAG over S: edge P→Q if Q cites P **or** Q uses a concept P introduces. Break cycles by year, then take the **transitive reduction**. Order the anchors topologically (year as tie-break). The **spine** is the max-score chain between consecutive anchors within the depth budget, which avoids rewarding long chains and works when anchors are incomparable. Other nodes become **branches** attached to their **latest** spine prerequisite, so they don't unlock too early. Stages are spine segments grouped by concept clusters. | ordered DAG |
| 8 | **Pedagogy pass** | `PedagogyAgent` names the stages, writes "why read this / what to focus on / what to skip", writes bridges ("Fast R-CNN fixes R-CNN's per-region CNN pass by…"), and may suggest swaps with a reason. Swaps are applied only if they keep the DAG valid. | `PathPlan` |
| 9 | **Open problems** (deferred) | Runs **after finalise**, in the background, once the frontier and survey PDFs are downloaded and parsed. `OpenProblemsMiner` reads their limitations/future-work sections and outputs sourced problem statements plus "attacked by" recent papers. This is **hidden** until the Socratic stage. | `open_problems` |
| 10 | **Implementability** | Part of the step-6 batch call (abstract + TLDR): level, component, and the *dataset the paper reports*. Re-checked from the full text when the exercise is generated. | node tags |
| 11 | **Proposal** | Status `draft`. The UI shows the DAG with scores. You can drop, add (search), reorder within the DAG constraints, toggle implementability, or ask "regenerate stage 2 with more depth". **Finalise** sets status to `ready` and queues PDF downloads for the first stage. | path |

### 5.1 Score (shown on every paper card)

```
topic_centroid = mean(specter2(seed papers))      # text has no SPECTER vector; seeds from step 2
relevance   = cos(specter2(paper), topic_centroid)                   # 0..1
citations   = log1p(c) / log1p(p90_citations_for_year_bucket)        # age-normalised, clipped 0..1
influence   = log1p(influential_c) / log1p(p90_influential_bucket)
centrality  = pagerank in induced pool subgraph, min-max normalised
coverage    = MMR marginal gain vs already-selected set over TopicSpec subtopics (computed in select)
score = 0.35*relevance + 0.20*citations + 0.15*influence + 0.15*centrality + 0.15*coverage
frontier_score (quota slots only) = 0.6*relevance + 0.4*norm(citations / months_since_pub)
```
The weights live in Settings ("Advanced: ranking weights"). The LLM pass in step 8 can flag
pedagogical misfits, and the card shows "LLM: kept/swapped because …".

---

## 6. Reader

### 6.1 Frontend (`features/reader`)
- `pdfjs-dist`'s own **`PDFViewer`** component (it virtualises pages and owns `PDFFindController` and link handling, which are tightly coupled to it), with our highlight, area and margin overlays mounted into its page divs. We do not write a custom virtual list.
- **Toolbar:** zoom, fit width, page nav, find (pdf.js find controller), highlight colour picker, area tool, export annotated PDF.
- **Selection menu:** on selection, a floating menu offers *Highlight (colour)*, *Note*, *Explain (popover)*, *Ask in thread*, *Add to review*. The area tool drags a rectangle and offers the same menu. The crop is rendered from the canvas at 2× to PNG.
- **Highlight colours/tags** (configurable): 🟨 key idea, 🟥 confusing (auto-creates a review card), 🟦 method, 🟩 result, 🟪 question.
- **Clickable citations:** a `[12]` marker or a PDF link opens a hover card with the resolved paper (title, year, TLDR, citations) and actions: *Open*, *Add to path (as branch)*, *Ask how it relates*.
- **Margin rail:** icons for notes and threads aligned to their page and y-position. Clicking one opens the thread.
- **Right panel tabs:** *Threads* · *Notes* · *Concepts in this paper* · *Path context* ("you've read X; this paper builds on it by …").
- **Reading telemetry** for the streak: a heartbeat every 15 s while the tab is visible and focused and there was input or scroll in the last 60 s. It is sent with the current page, so we know pages seen and active minutes.

### 6.2 Annotation anchoring
Stored as `{page, rects: [[x0,y0,x1,y1] in unrotated PDF user space], quote_exact, quote_prefix,
quote_suffix, text_offset (into backend canonical text), anchor_sha}`. These are W3C-style
TextQuote and TextPosition selectors. Selection `getClientRects()` output is merged per line before
saving. Annotations and reading progress are keyed by **`paper_id`**, not by file, so a second copy
or a new arXiv version of the same paper keeps your notes. `anchor_sha` records which file the rects
came from. On a sha mismatch (a new version, or an edited watched file) we re-anchor with the quote
selector and fuzzy match, and flag orphans.

### 6.3 Ask flow
1. The frontend posts `/api/qa/ask {paper_id, anchor (quote/rects or image), question, mode: popover|thread, thread_id?}` → `{run_id}`.
2. The backend runs `ReaderQAAgent` with deps `{paper_id, path_id, anchor}`. The user message contains the anchor **plus its surrounding paragraph**, so popover answers start without a tool round-trip, which matters for the CLI's few-second latency. The agent uses tools to read the section, search the paper, follow references, and check what you have already read on the path.
3. Events stream on the **single multiplexed SSE channel** (`GET /api/events`; `EventSource` cannot POST, and HTTP/1.1 allows only 6 connections per host, shared with PDF range requests), tagged with `run_id`: `text-delta` events, then `ref` events (from `cite_reading`), then `done`.
4. **Popover mode** has a short-answer instruction and shows "Continue in thread". **Thread mode** persists to `threads` (turns live in the conversation store, chips in `thread_turn_refs`) and becomes a margin icon. Follow-ups reuse the thread (CLI providers use `--resume`).
5. Ref chips: *§3.2 of this paper* (scrolls), *Fast R-CNN (2015)* (open / add to path), *Concept: RoI pooling* (concept card).

### 6.4 Export
**pikepdf** writes standard highlight, text-note and square annotations, with threads flattened
into note contents, to a **copy** (`<title>.annotated.pdf`).

---

## 7. Quizzes, review, and open problems

### 7.1 Paper quiz
- Triggered by "Mark as finished" or reaching the last page. `QuizGenAgent` writes 5–8 questions:
  about 3 MCQ (recall and recognition) and about 3–5 short "explain why / what would happen if"
  questions, each tied to a concept and a source page. Generation can start in the background once
  you pass 70% of the pages, so the quiz is ready immediately.
- MCQs are graded locally. Short answers go to `QuizGradeAgent` with the rubric, and the answer key
  is hidden from you until you submit. Feedback links to the page.
- **Finishing the quiz is mandatory.** The next spine paper stays **locked** until this paper's quiz is
  completed and submitted. There is no "skip anyway". A score of ≥70% is a **pass**. Below 70% the node
  still completes, but it is flagged "needs review": every missed concept becomes an FSRS card right
  away, and a **retake** with freshly generated questions is offered. A path-level setting to
  *require a pass* (not just completion) is designed in but **off by default**. Branch papers follow
  the same rule for their own children. Implementation exercises stay optional and never gate
  progress. Each miss creates an FSRS card and lowers that concept's mastery.

### 7.2 Spaced review (`review/fsrs.py`, using the `fsrs` PyPI package)
- Card sources: missed quiz questions, 🟥 "confusing" highlights (front = quote plus "explain";
  back = the agent's answer from the thread), and manual "Add to review".
- Daily **Review** screen: you answer, the agent grades free text (MCQ locally), and the FSRS
  rating is Again/Hard/Good/Easy (suggested by the grade, editable). Concept mastery is an EWMA of
  quiz and review outcomes per concept, and it colours the concept map.

### 7.3 Open-problems stage (Socratic)
1. **Unlocked** after the last spine node. Prompt: "Based on everything you've read, what are the main open problems in ⟨topic⟩, and why are they hard?"
2. You write a free-form answer, with no hints shown.
3. `SocraticAgent` extracts your claims, then **challenges** them one at a time ("You say small-object detection is unsolved. Feature Pyramid Networks claimed to address it. What does FPN *not* fix?"), citing path papers and related literature through tools. 4–8 turns. You can say "I'm done".
4. **Assessment** with rubric scores (1–5): *coverage* (vs. sourced open problems), *depth/causality*, *evidence use*, *calibration* (do you know what you don't know), *originality*. Plus a verdict, misconceptions, and missed problems.
5. **Reveal:** the sourced open-problems list with "attacked by" recent papers, each addable as a new branch or as the seed of a **new path**.

---

## 8. Implementation quizzes & compute

### 8.1 Exercise authoring (`ImplAuthorAgent`)
Generated on demand for nodes tagged `full` or `partial`. Contents:
- `spec.md`: what to implement, with links to paper sections and equations.
- **Levels:**
  - **L1 Components** (CPU, seconds): skeleton files with `TODO`s, e.g. `iou()`, `roi_pool()`, `bbox_regression_targets()`. Hidden pytest tests check shapes, dtypes, small numeric cases against reference values, and gradients where relevant.
  - **L2 Assemble** (CPU/GPU, minutes): a model forward pass on dummy inputs, plus parameter-count and output-shape tests.
  - **L3 Train on a subset** (GPU recommended): train on **the dataset the paper reports**, on a subset you choose. The `train.py` template is pre-wired with `torch.utils.tensorboard.SummaryWriter` (loss, metrics, LR, sample predictions). Success means beating a stated sanity threshold on the subset (e.g. "mAP@0.5 > 0.15 on 500 VOC images after 2 epochs"), not reproducing the paper.
- `requirements` (pinned torch/torchvision versions, extras) and a `solution/`, hidden and revealed only on "give up". Hints escalate from conceptual, to pointing at the line, to a partial snippet.
- **Validation before showing:** the author agent's tests are run against its own `solution/` in the runner. If they fail, the agent gets the failure and retries, up to 3 times, so you never get broken tests.

### 8.2 Datasets (`runners/datasets/`)
- A registry of adapters: `torchvision` (VOC, COCO, CIFAR, ImageNet-subsets via HF), `hf_datasets`, `url_archive`, and `user_folder`. `ImplementabilityAgent` proposes `{name, source, reported_in}`, and `datasets.lookup` maps it to an adapter.
- **Subset picker UI:** a number of samples or a fraction, the classes (for classification/detection), the split, and a seed. Shows the estimated download size and disk use. **Confirmation is required** before downloading. When an adapter allows it, only the needed shards or files are downloaded.
- Cache: `~/.paperpath/datasets/<name>/<version>/`, with subsets as index files (no copies). For remote runners the subset is materialised and rsynced, or downloaded on the pod (the faster of the two).
- Licence or registration-gated datasets (e.g. ImageNet, COCO terms) show the terms and need manual download plus "attach folder".

### 8.3 Runners (`runners/`)

```python
class Runner(Protocol):
    kind: Literal["local","ssh","runpod"]
    async def estimate(self, job: RunSpec) -> Estimate          # time, $/hr, total est.
    async def prepare(self, job: RunSpec) -> Handle             # env, code, data sync
    async def run(self, h: Handle, cmd: list[str]) -> AsyncIterator[LogLine]
    async def fetch_artifacts(self, h: Handle) -> Path          # tb logs, checkpoints (opt.)
    async def teardown(self, h: Handle) -> None
```
- **Local:** a `uv`-managed venv per requirements hash at `~/.paperpath/envs/<hash>`, created once with a progress job. Runs are subprocesses with a wall-clock timeout, `cwd` set to a per-run dir, a **scrubbed environment** (no API keys or tokens inherited), and MPS/CUDA auto-detected. Workspace filenames are validated against path traversal. **Not a security sandbox**, and we make no network or memory-limit claims, because macOS can't enforce them. The code is yours plus agent-authored tests, and the UI shows the test code before the first run.
- **Agent-authored requirements** are shown to you and need confirmation before install. Packages outside an allowlist (torch, torchvision, numpy, scipy, pytest, tensorboard, datasets, pycocotools, …) are highlighted.
- **SSH:** a host from `~/.ssh/config` or user/host/key. rsync code and subset, run under `tmux` / `nohup` so a disconnect doesn't kill it, stream logs over SSH, and rsync the TensorBoard logs back every 30 s.
- **RunPod:** API key in the keyring. Pick a GPU type and region; it shows $/hr and a total estimate. Every start needs explicit confirmation showing the cost. Guards that **don't depend on the laptop staying awake**:
  1. The pod id and a `paperpath-<run_id>` name tag are persisted in `impl_runs` **before** provisioning.
  2. An **on-pod dead-man switch**: the pod's entry script self-terminates through the RunPod API after `min(budget / $hr, max_runtime)` wall-clock and after N minutes idle, even if the server dies.
  3. Completion **terminates** the pod (stopped pods still bill storage).
  4. Server startup **sweeps orphans**: any `paperpath-*` pod without a live run is terminated, after a notice.
  5. A per-run budget cap (default $5) and a **global monthly cap**.
  Spend is tracked in `impl_runs.cost_actual`.
- **TensorBoard manager:** spawns `tensorboard --logdir <runs> --port <free>` on demand, on a **separate port** (not proxied on the app origin, because generated-code output must not get same-origin access to our API), and embeds it in a **sandboxed iframe**. It is killed when idle.

### 8.4 Impl screen flow
Spec on the left, Monaco editor (multi-file tabs) in the centre, and on the right a tabbed panel:
*Tests* · *Console* · *TensorBoard* · *Hints*. A runner picker sits in the header. **Run tests**
runs pytest with JSON output; results map to a test list with diffs. Each failure offers "Explain
this failure", which goes to `ImplHintAgent`. Passing a level awards focus points.

---

## 9. Streak & focus points (`services/streak.py`)

**Events → points** (`activity_events`):

| Event | Points |
|---|---|
| Active reading minute (heartbeat-verified) | 1.0 |
| Paper quiz completed | 5 + 10 × score |
| Review card done | 0.5 (cap 15/day) |
| Impl level passed | L1: 8 · L2: 12 · L3: 20 |
| Open-problems session completed | 15 |
| Path finalised / note ≥ 50 words | 2 / 1 (caps apply) |

**Adaptive goal.** The rollover hour is configurable (default 04:00 local). Rollover is computed
**lazily** on the first request after it, walking each elapsed day, because the server is usually
not running at 04:00. The goal is **frozen at day start**, and each `day` row stores its UTC
offset, so travel doesn't rewrite history.
```
base      = median(points over last 14 *active* days)   (or onboarding goal if <5 days of data)
goal      = clamp(round(base * 1.05), floor=user_floor (default 15),
                  ceil=min(prev_goal * 1.15, user_ceiling (default 60)))
plateau:  if goal was met on ≥10 of last 14 days AND goal ≥ user_ceiling*0.9 → hold, don't grow
if yesterday missed (not frozen):  goal = max(floor, round(prev_goal * 0.90))   # ease off
```
The ceiling and plateau stop the goal compounding about 5% a week forever when you hit it exactly.
- **Streak** means consecutive days with `points ≥ goal`. **Freezes:** earn 1 per 7 *met* days (frozen days don't count toward earning), hold at most 2, and they are applied automatically on a missed day. A frozen day keeps the streak and does **not** trigger the 0.9 ease-off.
- **Anti-farming:** `activity_events` has an idempotency key (e.g. `quiz:<id>:first_completion`), so retaking a quiz or re-reviewing a card the same day doesn't add points again.
- **UI:** a streak flame, a "today" progress ring (points / goal), a 26-week heatmap, a goal trend sparkline, and a "Why this goal?" tooltip that shows the formula with your numbers.
- **Optional reminder:** a desktop notification through the browser Notification API at a time you choose (the tab must be open). An optional `paperpath remind` installs a launchd/cron entry.

---

## 10. Database schema (SQLite today, portable SQL by design)

### 10.1 The `sql/` folder is the source of truth
The schema lives in **plain `.sql` files** at the repo root (`sql/`, see §2.1), not in ORM code.
This keeps it readable and reviewable, and it makes a later move to Postgres (or anything else) a
matter of porting SQL files.
- **`sql/migrations/NNNN_<name>.sql`:** forward-only, numbered, one transaction each. These are the **only** way the DB changes. Each step has an optional dialect-specific companion, `sql/migrations/sqlite/NNNN_<name>.sql` (FTS5, `vec0`, triggers, pragmas), which runs right after the portable file. A future `sql/migrations/postgres/` would hold pgvector and `tsvector` equivalents.
- **`sql/schema/*.sql`:** a **generated snapshot** of the full current schema, one file per domain (library, concepts, paths, reading, quiz/review, impl, habit, system) plus `sqlite_extras.sql`. Produce it with `paperpath db dump-schema`. CI fails if the snapshot differs from "apply all migrations to an empty DB". You read the schema here; you change it in migrations. This is the Rails `structure.sql` pattern.
- **Runner** (`db/migrate.py`, about 80 lines): a `schema_migrations(version, name, checksum, applied_at)` table. It applies pending files in order, refuses to start if an applied file's checksum changed, and backs up `paperpath.db` before migrating. **Alembic is not used.**
- **Portable SQL conventions** (`sql/README.md`):
  - Types are limited to `TEXT`, `INTEGER`, `REAL`, `BLOB`.
  - JSON columns are `TEXT` with a `_json` suffix.
  - Timestamps are `TEXT` ISO-8601 UTC with an `_at` suffix; booleans are `INTEGER` 0/1 with an `is_`/`has_` prefix; enums are `TEXT`, validated in Pydantic.
  - Explicit `REFERENCES … ON DELETE …` on every foreign key, and explicit index names (`ix_<table>_<cols>`, `uq_<table>_<cols>`).
  - No `AUTOINCREMENT`, no SQLite-only functions in portable files, and table and column names in `snake_case`.
- **ORM:** SQLModel classes in `db/models.py` **mirror** the SQL; they are never used to create tables. A **schema-drift test** builds a DB from `sql/migrations`, reflects it, and compares it with the SQLModel metadata, so the two can't diverge.
- **Seeds:** `sql/seeds/dev_seed.sql` holds the sample R-CNN path used by dev mode and the Playwright e2e suite.

The table list below is the **conceptual view**. The **authoritative, stress-tested DDL** is
`docs/design/db/0001_init.draft.sql` plus `0001_init.sqlite.draft.sql`. It becomes
`sql/migrations/0001_init.sql` in Phase 0. Where this list and the draft DDL differ, **the DDL wins**.

### 10.2 Stress test (done before Phase 0; full report: `docs/design/db-stress-test.md`)
The schema as first written failed **28 of 51** checks at heavy-user scale. The scale was 60k papers,
1.5M citations, 250k chunks, 400k activity events, 600k job events and 120k agent runs, measured
for latency, query plan and storage. The biggest problems:
- per-paper keyword search scanned the whole corpus (256 ms);
- per-paper vector search returned the **wrong rows**;
- a sqlite-vec partition setting would have wasted about 1.5 GB;
- deleting a path or a conversation **failed** on foreign keys;
- cascades scanned child tables because FK columns weren't indexed;
- agent traces took 25% of the file.

All of these are fixed in the draft DDL, which has **no unindexed FK columns and no FK without an
explicit `ON DELETE`**. Every UI query now runs in ≤ 0.2 ms, except library search (2.5 ms) and
per-paper keyword search (15 ms, worst-case text). Cascades take ≤ 46 ms. The report's **ten database
rules** (§4 there) bind every phase, and **CI fails on any new `SCAN`/`TEMP B-TREE` in a registered
hot query**.

### 10.3 Conceptual table list

**Key convention:** tables that back a `vec0` or FTS5 virtual table (`papers`, `chunks`,
`concepts`) use **`INTEGER PRIMARY KEY`**, because implicit rowids can be renumbered by `VACUUM`,
which would silently corrupt the vector and FTS mappings. All other tables use ULID text PKs.
Enums are stored as TEXT without CHECK constraints (they're validated in Pydantic), which keeps
migrations simple.

```sql
-- library -------------------------------------------------------------
papers(id INTEGER PK, s2_id UQ, arxiv_id UQ, doi UQ, openalex_id UQ, title, abstract, year, venue,
       authors JSON, citation_count, influential_citation_count, tldr, oa_pdf_url,
       fields JSON, metadata_fetched_at, created_at, updated_at,
       title_norm (indexed with year, for the resolver), is_in_library (denormalised flag))
paper_files(id INTEGER PK (vec partition key), paper_id FK→papers NULL ON DELETE SET NULL, path UQ, source ENUM(managed,watched,upload),
            sha256 (indexed, not unique: the same PDF can sit in two folders), arxiv_version,
            size, page_count, parse_status ENUM(pending,parsed,failed), parse_error, parsed_at, created_at,
            chunk_lo, chunk_hi)   -- contiguous chunk id range per file → FTS rowid-range filter
watched_folders(id PK, path UQ, recursive BOOL, enabled BOOL, last_scan_at)
citations(citing_id FK→papers, cited_id FK→papers, is_influential BOOL, intents JSON,
          contexts JSON, PRIMARY KEY(citing_id, cited_id)) WITHOUT ROWID  -- + index (cited_id, citing_id)
sections(id PK, paper_file_id FK ON DELETE CASCADE, idx, title, level, page_start, page_end, char_start, char_end)
chunks(id INTEGER PK, paper_file_id FK ON DELETE CASCADE, section_id FK, page, text, char_start, char_end)
chunks_fts         -- FTS5 external-content over chunks.text, synced by triggers; per-paper: rowid BETWEEN chunk_lo AND chunk_hi
vec_chunks_<model> -- vec0 PER embedding model+dim, `paper_file_n integer partition key, chunk_size=128`
vec_library_papers_<model> -- one vector per LIBRARY paper (stage 1 of library-wide semantic search)
library_fts        -- FTS5 over title+abstract of library papers only (triggers on is_in_library)
embed_models(name PK, dim, table_suffix, active BOOL)   -- switching model → re-embed job
bib_entries(id PK, paper_file_id FK ON DELETE CASCADE, marker, raw_text, resolved_paper_id FK NULL,
            dest_page, dest_rect JSON, confidence)

-- concepts ------------------------------------------------------------
concepts(id INTEGER PK, name UQ, aliases JSON, description, created_at)
vec_concepts_<model> -- vec0 over concept name+description embeddings
paper_concepts(paper_id FK, concept_id FK, role ENUM(introduces,uses,improves), evidence,
               PRIMARY KEY(paper_id, concept_id, role))
concept_edges(src FK→concepts, dst FK→concepts, kind ENUM(prerequisite,related,refines),
              weight, PRIMARY KEY(src,dst,kind))
concept_mastery(concept_id PK FK, mastery REAL, n_obs, updated_at)

-- paths ---------------------------------------------------------------
paths(id PK, title, input_kind ENUM(text,papers,folder,extension), input JSON, depth ENUM(quick,standard,deep),
      topic_spec JSON, status ENUM(building,draft,ready,completed,archived), build_job_id FK,
      parent_path_id FK NULL, extension_kind ENUM(frontier,deeper,open_problem,weak_concept) NULL,
      completed_at, archived_at, created_at, updated_at)        -- extensions add stages or link a child path
path_nodes(id PK, path_id FK, paper_id FK NULL, kind ENUM(paper,open_problems), stage_idx,
           stage_title, order_idx, on_spine BOOL, is_anchor BOOL, branch_of FK→path_nodes NULL,
           rationale, focus JSON, score_breakdown JSON, implementability ENUM(full,partial,none),
           impl_override BOOL, dataset_spec JSON, status ENUM(locked,available,reading,quiz,done))
path_edges(path_id FK, src FK→path_nodes, dst FK→path_nodes, kind ENUM(cites,concept,pedagogy))
open_problems(id PK, path_id FK, statement, sources JSON, attacked_by JSON, revealed BOOL)
candidate_pool(path_id FK, paper_id FK, score REAL, score_breakdown JSON, selected BOOL, reason,
               PRIMARY KEY(path_id, paper_id)) WITHOUT ROWID  -- "why not X?"; score is a real column, not JSON

-- reading & Q&A -------------------------------------------------------
annotations(id PK, paper_id FK ON DELETE CASCADE, anchor_sha, kind ENUM(highlight,note,area), color, tag,
            page, rects JSON (PDF user space), quote_exact, quote_prefix, quote_suffix, text_offset,
            image_path, note_md, orphaned BOOL, created_at, updated_at)
threads(id PK, paper_id FK ON DELETE CASCADE, annotation_id FK NULL ON DELETE SET NULL,
        path_id FK NULL, title, conversation_id FK→conversations, created_at, updated_at)
-- pydantic-ai ConversationStore backing tables (SqliteConversationStore) ------------------
conversations(conversation_id PK, head_id, scope, forked_from, forked_at, title, metadata_json,
              usage_json, deferred_tool_requests_json, branches_json, revision, format_version, updated_at)
conversation_entries(id PK, conversation_id FK ON DELETE CASCADE, parent_id NULL, kind,
                     message_json, created_at)      -- each message stored once, linked list
-- conversations / conversation_entries back pydantic-ai's ConversationStore; entries belong to a LINEAGE
-- (root conversation id, shared with forks) and are released by a per-lineage sweep, never by cascade
thread_turn_refs(entry_id PK FK→conversation_entries, thread_id FK, refs JSON, agent_run_id)
         -- "required reading" chips per assistant turn. (The `messages` table was REMOVED: it duplicated the store.)
reading_progress(paper_id PK FK, last_page, max_page, pages_seen JSON, active_seconds, finished_at)

-- quizzes & review ----------------------------------------------------
quizzes(id PK, path_node_id FK NULL, paper_id FK, kind ENUM(paper,impl,open_problems),
        status ENUM(generating,ready,in_progress,graded), score, created_at, completed_at)
quiz_questions(id PK, quiz_id FK, idx, qtype ENUM(mcq,short), prompt, options JSON,
               answer_key JSON, rubric, concept_id FK NULL, source_page)
quiz_sessions(id PK, quiz_id FK ON DELETE CASCADE, attempt_no, score, started_at, submitted_at)
quiz_attempts(id PK, session_id FK ON DELETE CASCADE, question_id FK, response, score, feedback,
              misconception, graded_at)
socratic_sessions(id PK, path_id FK, initial_answer, turns JSON, assessment JSON, status)
review_cards(id PK, source_kind ENUM(quiz,highlight,manual), source_id, concept_id FK NULL,
             front, back, fsrs JSON, due_at, suspended BOOL, created_at)
review_logs(id PK, card_id FK, rating, response, grade, reviewed_at)

-- implementation ------------------------------------------------------
impl_exercises(id PK, path_node_id FK, paper_id FK, spec_md, levels JSON, files JSON,
               tests JSON, solution JSON, requirements JSON, dataset_spec JSON,
               validated BOOL, created_at)
impl_workspaces(id PK, exercise_id FK, dir_path, level_status JSON, updated_at) -- user code lives ON DISK only
datasets(id PK, name, adapter, version, spec JSON, path, size_bytes, license_note, created_at)
dataset_subsets(id PK, dataset_id FK, spec JSON, index_path, n_samples)
runners(id PK, kind ENUM(local,ssh,runpod), name, config JSON, secret_ref, is_default)
impl_runs(id PK, workspace_id FK, runner_id FK, level, status ENUM(queued,provisioning,running,
          succeeded,failed,cancelled), cmd JSON, log_path, tb_logdir, result JSON,
          cost_estimate, cost_actual, budget_cap, remote_ref JSON (pod id + name tag, written
          BEFORE provisioning), deadman_deadline, started_at, ended_at)
spend_ledger(month PK, runpod_usd, cap_usd)

-- habit ---------------------------------------------------------------
activity_events(id PK, ts, day, utc_offset_min, kind, points, idempotency_key UQ,
                paper_id NULL, path_id NULL, meta JSON)
daily_stats(day PK, utc_offset_min, points, goal (frozen at day start), met BOOL, freeze_used BOOL)
streak_state(id=1 PK, current, longest, freezes, met_days_since_freeze, last_rollover_day)

-- system --------------------------------------------------------------
settings(key PK, value JSON)
providers(id PK, kind, name, model, base_url, secret_ref, capabilities JSON, is_default)
role_routing(role PK, provider_id FK)
jobs(id PK, kind, status ENUM(queued,running,succeeded,failed,cancelled), progress REAL,
     stage, payload JSON, result JSON, error, parent_id NULL, created_at, started_at, ended_at)
job_steps(job_id FK ON DELETE CASCADE, step, status, output JSON, finished_at,
          PRIMARY KEY(job_id, step))                    -- checkpoints → resumable path builds
job_events(id PK, job_id FK ON DELETE CASCADE, ts, level, message, data JSON)
agent_runs(id PK, agent, agent_version, role, provider_id, model, status, input_tokens, output_tokens,
           cost_usd, duration_ms, error, created_at)   -- index (agent, created_at)
agent_run_traces(run_id PK FK, trace_zlib BLOB, raw_bytes, created_at)   -- split out + compressed; 30 days / 500 MB
http_cache(key PK, source, body JSON, status, fetched_at, ttl_s, expires_at (indexed))
```
**Indexes:** see the draft DDL (59 named indexes). Representative ones: `citations(cited_id, citing_id)`, `paper_files(sha256)`, `paper_files(paper_id)`,
`chunks(paper_file_id)`, `path_nodes(path_id, order_idx)`, `path_edges(path_id)`,
`annotations(paper_id, page)`, `threads(paper_id)`, `review_cards(due_at) WHERE NOT suspended`,
`activity_events(day)`, `job_events(job_id, id)`, `agent_runs(created_at)`.

**Notes:** WAL mode and `PRAGMA foreign_keys=ON` on every connection. One writer connection is
serialised through an asyncio lock, which is **never held across an await on an agent or network
call** (§3.4), plus a pool of read connections. SQLite `ALTER` limits are handled inside the
migration files with the standard create-copy-swap pattern. `vec0` and FTS5 live only in
`sql/migrations/sqlite/`. Secrets are **never** stored in the DB: only `secret_ref` keys into the
OS keyring (`keyring` library), with a `.env` fallback for headless Linux. Deleting a paper asks for
confirmation, then cascades as declared above.

---

## 11. API surface (REST + SSE, all under `/api`)

```
GET  /library/papers?q=&filter=         POST /library/import {paths[]|folder}
POST /library/watched {path}            GET  /library/papers/{id}   GET /files/{id}/pdf (range)
POST /library/arxiv/search {q}          POST /library/fetch {arxiv_id|s2_id}
GET  /papers/{id}/outline|sections|bib|concepts

POST /paths {input_kind, input, depth}  → {path_id, job_id}
GET  /paths  GET /paths/{id}  PATCH /paths/{id}/nodes (edit draft)  POST /paths/{id}/finalize
POST /paths/{id}/regenerate {stage_idx, instruction}
POST /paths/{id}/extend {kind, stage_idx?, open_problem_id?, concept_id?} → {path_id, job_id}
POST /paths/{id}/archive|resume   GET /paths?status=active|completed|archived
GET  /paths/{id}/graph?kind=citation|concept   GET /paths/{id}/candidates (why-not-X)

GET/POST/PATCH/DELETE /files/{id}/annotations      POST /files/{id}/export
GET  /events  (the ONE multiplexed SSE stream: jobs, agent text deltas, run logs; tagged by id)
POST /qa/ask → {run_id}    GET /threads/{id}   POST /threads/{id}/messages → {run_id}

POST /quiz/paper/{node_id}  GET /quiz/{id}  POST /quiz/{id}/answer  POST /quiz/{id}/submit
POST /openproblems/{path_id}/start  POST /openproblems/{sid}/turn → {run_id}  POST /openproblems/{sid}/finish

POST /impl/{node_id}/exercise   GET /impl/workspace/{id}   PUT /impl/workspace/{id}/files
POST /impl/workspace/{id}/run {level, runner_id} → run_id   GET /runs/{id}/logs (SSE)
POST /runs/{id}/cancel  GET /runs/{id}/tensorboard → {port}  POST /impl/hint
POST /impl/workspace/{id}/requirements/approve
GET /datasets  POST /datasets/estimate  POST /datasets/subsets

GET /review/due  POST /review/{card_id}/answer
POST /activity/heartbeat   GET /streak   GET /streak/heatmap
GET/PUT /settings  GET/POST/PATCH /providers  POST /providers/{id}/test  GET/PUT /routing
GET/POST /runners  POST /runners/{id}/test
GET /jobs/{id}  GET /agent-runs
```
**Security of the localhost server.** The app runs generated code and holds provider credentials,
so other web pages must not be able to drive it.
- Binds to **127.0.0.1 only**, with an exact **`Host` allowlist** (`127.0.0.1:<port>`, `localhost:<port>`), which defeats DNS rebinding.
- **CSRF:** a random per-launch token is injected into the served SPA HTML and must be sent as an `X-PaperPath-Token` **header** on every request. Cookies are not used for auth, because they are ambient and not port-scoped. `Origin` must match. **No GET endpoint changes state.**
- The SSE stream and PDF range requests (GET) also require the token, as a query parameter that is valid only for that launch.
- There is no MCP or HTTP tool endpoint at all: Claude Code tools run in-process over stdio (§3.2).
- TensorBoard runs on its own port in a sandboxed iframe (§8.3), and runner subprocesses get a scrubbed environment.

---

## 12. Frontend structure
- **Navigation (revised after UI review):** the top-level nav is only **Today · Paths · Library · Review · Preferences**, plus a **+ New path** button and a **Now reading** shortcut. Quiz and Implement are **steps of a paper**, not destinations: every paper screen shows a stepper **Read → Quiz → Implement** (Implement appears only for implementable papers and is optional). **Open problems** is the final stage of a path, reached from the path view.
- **Paths history** (`/paths`): Active / Completed / Archived. Completed paths offer **Extend…**:
  - *catch up on the frontier:* a new stage of papers published since completion, ranked by citation velocity;
  - *go deeper on a stage:* gap-filling papers between existing stages;
  - *branch from an open problem:* a linked child path;
  - *shore up a weak concept:* a short targeted path.
  Extensions reuse the path-builder pipeline with the existing path's papers as **anchors** and the papers already read as *excluded*. Progress, notes and mastery carry over. Paths can also be archived, resumed, or rebuilt with fresh papers.
- **Routing** (TanStack Router): `/` Home · `/paths` · `/paths/new` · `/paths/:id` · `/paths/:id/papers/:nodeId/{read,quiz,implement}` · `/paths/:id/open-problems` · `/read/:paperId` (a library paper outside any path) · `/review` · `/library` · `/settings/*` · `/runs`.
- **State:** TanStack Query for server state, Zustand for reader UI state (tool, colour, zoom), and a `useSSE` hook with reconnect.
- **Graphs:** **React Flow** (xyflow) with an ELK layered layout for the path DAG (spine highlighted). **Cytoscape.js** with fcose for the citation and concept graphs (force layout handles a few hundred nodes).
- **Editor:** `@monaco-editor/react` with a Python language config. Pyright LSP is a later nice-to-have.
- **Design:** a calm reading-first aesthetic, light/dark/sepia reader themes, keyboard shortcuts (`h` highlight, `n` note, `a` ask, `/` search, `j/k` pages).

---

## 13. Packaging, dev & OSS
- **Python:** `uv`, **Python ≥3.12** (pydantic-ai needs ≥3.11; this machine has 3.10, so uv will install 3.12 for the project). **`pydantic-ai-slim[spec,anthropic,openai,google,xai]>=2.73`**, pinned in `uv.lock` and bumped deliberately. `claude-agent-sdk` is pinned too. Optional extras: `paperpath[grobid]`, `paperpath[local-embed]` (default on), `paperpath[runpod]`. The frontend is built in CI, and the static bundle is shipped inside the wheel, so `uvx paperpath serve` works with no Node.
- **`paperpath doctor`** checks that the `claude`/`codex` CLIs exist and are authenticated, that Ollama is reachable, S2 key validity, disk space, torch/MPS/CUDA, and TensorBoard.
- **CI:** GitHub Actions running ruff, mypy (strict on `services/`, `pathbuilder/` and `agents/factory/`), pytest with recorded fixtures (no live network), **`paperpath agents validate` + prompt snapshot tests**, the **SQL schema-snapshot and schema-drift checks**, vitest, a Playwright smoke test against a seeded DB, and the wheel build.
- **DB performance gate:** `tests/perf/` regenerates a 10%-scale DB with the stress-test generator, runs every registered hot query, and fails on a new `SCAN`/`TEMP B-TREE` (outside the whitelist) or a 3× timing regression. It also runs the FK audit (every FK column indexed, every FK has `ON DELETE`).
- **Agent tests:** pydantic-ai `TestModel` / `FunctionModel` for deterministic agent tests, and recorded SDK message fixtures for `ClaudeCodeModel`.
- **Docs:** README with a GIF, `CONTRIBUTING.md`, architecture docs, and a provider setup guide.
- **Git policy:** development stays local. Nothing is committed, pushed or published to GitHub/PyPI until **you explicitly approve**, after several rounds of e2e testing confirm the whole app works (the Playwright e2e suite plus manual walkthroughs on real papers and every provider).

---

## 14. Phases (everything gets built; each phase ends with a runnable demo)

**Scope decision: we build every feature in this plan.** Nothing is cut; the order is about risk.
Before each phase starts, I write **`docs/phases/M<n>.md`**, a detailed plan for that phase only:
tasks, files touched, the `sql/migrations` it adds, the agent YAMLs it adds, tests and the demo
script. You approve it before the build starts. After each phase, you test it e2e before we move on.

| M | Scope |
|---|---|
| **M0 Skeleton + two risk spikes** | Repo, uv/vite, FastAPI + SPA serve, `sql/` migration runner + `0001_init.sql` + schema snapshot + drift test, the **agent factory** (§3.5) with `validate`/`render`/`list` CLI, security middleware, settings, provider registry + `/providers/test` for all four kinds. **Spike A:** `ClaudeCodeModel` (tools + native output + retries + streaming), checked against the §3.2 kill criteria. **Spike B:** a deterministic path-builder CLI (steps 2–5 and 7, no LLM) run on 5 golden topics (R-CNN, diffusion models, GNNs, RLHF, NeRF). Its output becomes the **golden-path regression eval**. Plus `doctor`. |
| **M1 Library + Reader** | arXiv search/fetch, import, watched folders, parse/sections/chunks/embeddings, pdf.js reader with highlights, notes, colours/tags, area select, clickable citations, export. |
| **M2 Ask** | ReaderQA agent + toolsets, popover + threads + ref chips, SSE streaming on all providers. |
| **M3 Path builder** | The full pipeline (LLM steps), draft editor, path view, citation and concept graphs, "why not X". Golden-path eval in CI, run on recorded fixtures. |
| **M4 Quizzes + Review + Streak** | Paper quiz gen/grade, FSRS review, focus points, adaptive goal, home dashboard. |
| **M5 Implementation** | Exercise authoring + self-validation, Monaco workspace, local runner + envs, pytest integration, hints, dataset adapters + subset picker, TensorBoard. |
| **M6 Remote + Open problems** | SSH + RunPod runners with the dead-man switch and orphan sweep, the Socratic open-problems stage, polish, docs (including a **privacy doc** listing exactly what leaves the machine, the Windows position, and S2/OpenAlex attribution and terms). Then e2e test rounds with you, and a `v0.1.0` release **only after your go-ahead** (no git push before then). |

---

## 15. Risks & mitigations
| Risk | Mitigation |
|---|---|
| The Claude Code-as-pydantic-ai-Model bridge is novel; tool round-trips, streaming and retries may be brittle | It is **M0 Spike A**, with explicit kill criteria (§3.2). The fallback is pre-fetched tool results plus a single structured call. Codex no longer needs a bridge. |
| S2 rate limits (the shared pool 429s without a key, and keys need an application) | Aggressive caching, `/paper/batch`, a token bucket, and OpenAlex as **co-primary**. Onboarding links to the S2 key form, and the app works degraded without a key. |
| Bad concept canonicalisation creates a noisy concept map | Embedding clustering + LLM merge, user rename/merge in the UI, and concept evidence shown. |
| Agent-authored tests are wrong | Self-validate against the agent's own solution before showing (8.1). "Report broken test" regenerates it. |
| Running generated code locally | Show test code first, run as a subprocess with limits and in its own dir. Docs state plainly that it's not a sandbox. Optional Docker runner later. |
| RunPod cost overruns | Mandatory confirmation, idle auto-stop, a hard budget cap, and a teardown-on-crash watchdog that runs on server restart. |
| Large datasets (COCO is 20 GB) | Subset-first adapters, shard-level download, size shown before download, gated-dataset manual path. |
| Local models too weak for path pedagogy or grading | Role routing (use a stronger model for path/grading), and the UI shows which model produced each output. |

---

## 16. Open questions for you (answer anytime; defaults in **bold**)
1. Onboarding goal before any history exists: **15 focus points/day (≈15 min)**?
2. ~~Quiz gating~~ **Decided: finishing the quiz is mandatory** to unlock the next spine paper (§7.1). Requiring a ≥70% pass is an optional setting, off by default.
3. Multiple concurrent paths: allowed, with a "current path" on Home? **Yes.**
4. Default port **7878**?

---

## 17. Review log (Fable, staff-level review of draft v1)

The reviewer checked the plan against the pydantic-ai-slim 2.54.0 source, the local `claude` 2.1.331
and `codex` 0.153.2 `--help` output, and live Semantic Scholar calls. Every finding below has
been applied to this document unless it is marked **(your call)**.

| # | Finding | Resolution |
|---|---|---|
| B1 | Claude flags were wrong: `--permission-mode default` is invalid, and `--allowedTools` doesn't remove built-ins (prompt-injected PDFs could reach Bash/Read) | Lockdown with built-ins removed, settings sources empty, an empty cwd, no `--bare` (§3.2) |
| B2 | The Codex CLI shell can't be disabled. pydantic-ai already ships `OpenAICodexModel` (ChatGPT OAuth) | Codex now uses the built-in model. Claude uses `claude-agent-sdk` with in-process tools, so the `/mcp` endpoint is removed (§3.1–3.2) |
| B3 | Output-tool mapping was unsound (unions vs a single schema; dict outputs rejected by strict schemas) | Native output mode, JSON returned as a `TextPart`, no `dict` outputs (§3.2–3.3) |
| B4 | `Model` is stateless, `--resume` needed a home, and CLI-side tools bypass usage limits | provider_details session + prefix-hash resume/replay, limits in the bridge, `message_history` per thread (§3.2, §10) |
| B5 | Hang risks (lock held across await, CPU work on the loop, no subprocess kill) | Concurrency rules (§3.4) |
| B6 | S2 `/citations` ignores `sort` and caps at offset 10k | OpenAlex `cites:` sorted by count, plus S2 bulk search (§5 step 3) |
| B7 | Coverage needed concepts before step 6, and steps 6/9/10 needed PDFs before finalise | MMR over subtopics; concepts from abstract+TLDR; open problems deferred until after finalise (§5) |
| B8 | PyMuPDF is AGPL-3.0 | pypdfium2 + pdfminer.six + pikepdf (§0, §4.3, §6.4) |
| B9 | RunPod guards lived only in the server process, so a sleeping laptop meant unbounded billing | On-pod dead-man switch, terminate instead of stop, orphan sweep, monthly cap (§8.3). **(your call)** whether RunPod stays in v0.1 |
| I1–I2 | S2 keyless pool is degraded; topic centroid undefined; spine algorithm could fail; frontier papers under-scored | OpenAlex co-primary, seed centroid, anchor-to-anchor chains, transitive reduction, latest-prerequisite branches, frontier quota (§4.1, §5) |
| I3–I4 | rowid-keyed vec/FTS tables, mixed vector dims, schema gaps and missing indexes | INTEGER PKs, per-model vec tables, job_steps, quiz_sessions, idempotency keys, indexes, cascades (§10) |
| I5 | Cookie CSRF, token in URL, TensorBoard on the app origin, unreviewed `pip install` | Header token, Host allowlist, separate-port TB, requirements approval, scrubbed env (§8.3, §11) |
| I6–I7 | `EventSource` can't POST; pdf.js find/link handling is tied to `PDFViewer`; text offsets differed between pdf.js and the backend | One multiplexed SSE stream; use `PDFViewer`; backend text canonical, PDF user-space rects, annotations keyed by paper (§6, §11) |
| I8 | Goal compounds without bound; the server isn't running at 04:00 | Ceiling + plateau rule, lazy rollover, freeze rules, frozen-at-start goal (§9) |
| N | Milestone risk ordering; release hygiene | Path-builder spike + golden eval in M0, privacy doc (§14) |

### Reviewer's suggested cuts: **declined**
The reviewer suggested deferring RunPod, L3 training with TensorBoard, GROBID, watched folders,
annotated-PDF export and Codex. **Your decision: build everything, in phases** (§14). The risky
items are sequenced last.

### Version correction
The first review and my first API checks used pydantic-ai **2.54.0**, because pip on this
machine's Python 3.10 silently resolved the newest release that still supports it. The latest is
**2.73.0**, so I re-checked everything we rely on against it: `AgentSpec`, `from_spec`/`from_file`,
`TemplateStr`, `OpenAICodexModel` with `~/.codex/auth.json`, and per-run `model=`. All of it is
present. 2.73 adds `ConversationStore`, `ModelFallback`, `RetryOnModelErrors`, `Caching`,
`FileUnderstanding` and `Citations`, which are now adopted in §3.2 and §3.5.

## 18. First-round plan feedback (applied)
| Feedback | Change |
|---|---|
| Keep the SQL schema in `/sql` as `.sql` files, for easier DB migration | §10.1: plain-SQL forward-only migrations with a dialect split, a generated per-domain schema snapshot, portable SQL conventions, a drift test against the ORM mirror. Alembic was dropped. |
| All prompts in one place, human-readable, with defined templating | §3.5: every prompt lives in `agents/specs/*.yaml` plus `_fragments.yaml`. Handlebars only, one render context, fixed namespaces, structure tags, `render` CLI and snapshot tests. |
| Agent factory as a proper module, config-driven definitions, researched against current practice | §3.5: built on pydantic-ai 2.73's native `AgentSpec` and capabilities, with the `agents/factory/` module, custom capabilities for our toolsets, and validation tooling. |
| Build everything in phases, with a separate plan per phase | §14: `docs/phases/M<n>.md`, approved before each phase. |
| Finishing the quiz is mandatory | §7.1: the next spine paper stays locked until the quiz is completed. Requiring a pass is optional and off by default. |
| Stress-test the DB design before building | §10.2 + `docs/design/db-stress-test.md`: 28/51 checks failed in v1, all fixed in the draft DDL; 10 DB rules and a CI performance gate. |
| Post-M0 (2026-12-01): is offering Claude Code login allowed? | Subscription-login providers (Claude Code, Codex) are kept but are never the default and always show a terms warning (Anthropic's Agent SDK docs bar third-party claude.ai login without approval). An API key is the recommended default. Enforced in the API, registry, UI and doctor. |

### Surveys (2026-12-12)
Surveys (OpenAlex type `review`, S2 publication type Review, or survey/review/overview/tutorial/primer in
the title) never compete for path slots and never sit on the spine. The few relevant ones are sent to
`path_survey_check`, which keeps only surveys that teach the field in depth (tutorial-like, long, book-like)
as an optional companion overview: at most one, two at Deep. Signals passed to it: page count, teaching or
catalogue wording, and whether the web step recommended it. Verdicts are saved with the select step, so a
Retry doesn't repeat the check. A failed check keeps no survey and never fails the build. Surveys left out
stay in the pool for the open-problems step. The pedagogy prompt marks a companion as optional; the web
step asks for primary papers and at most one in-depth survey.

### Picking papers: web finds, recent papers, citations (2026-12-12)
- **Web finds count.** Papers the web step recommends that the database also finds relevant go in right
  after anchors and the foundational pick, up to a third of the path (at least 2). Before, they joined
  as seeds and competed like any other paper, so a real build dropped PPO and TD3 though both were found.
- **Recent papers need evidence** (`pathbuilder/recent.py`): accepted at a top venue (list in
  `TOP_VENUES`, matched against every venue a paper appeared in), recommended by the web step, or cited at
  24+ a year for its age. If none qualifies, the slot stays empty. The invariant is now "≥1 frontier paper
  when one qualifies".
- **Surveys are also recognised from the abstract's opening** ("this paper reviews…", "in this survey…"),
  and from titles ending "– the state of the art". (Superseded on 2026-12-13: wording now only flags a
  paper for the model, see below.)
- **Citation count and citations per year** go to the survey check as signals.

### Who decides what is a survey (2026-12-13)
Rules decide only the clear cases: the source's type (`review`) or a title that plainly says so ("A survey
of …", "…: a review", "survey on …"). Anything less clear (a title word like "overview", an abstract that
opens "this paper reviews…") only **flags** the paper. `path_survey_check` (v2) now runs *before*
selection and reads the top clear surveys (up to 4, for depth) and the top flagged papers (up to 8), and
answers per paper: `primary` (it competes like any other paper), `list` (left out) or `in_depth` (left
out of selection, may join as the optional overview). Clear surveys stay out whatever it says. If the
check fails, clear surveys stay out, flagged papers are treated as primary, and no overview joins:
wording alone never drops a paper. The verdicts live on `Pool.survey_verdict`; `Pool.left_out()` is the
one place selection, ordering, swaps and the checks ask. Retry reuses saved verdicts (old saves are read
as clear-survey verdicts).

### Recency (2026-12-13)
New path has **Recency** (Classics · Balanced · Recent, default Balanced) and an optional **From year** with
"Keep 1–2 foundations from before" (on by default, only active with a year). Stored in `paths.input_json`
(`recency`, `from_year`, `keep_foundations`), so Retry and Rebuild keep them. Selection (`select.py`):
Classics takes two foundational picks, a frontier quota of total//8 and tilts the greedy fill up to
`AGE_TILT` towards older papers; Recent takes one, a quota of max(2, total//4) and tilts towards newer
ones, and keeps papers from the oldest quartile out of the fill (they come in only as anchors, the
foundation pick or web finds; seen live: Recent still filled with 2006–2015 papers). A From year leaves
out every older paper except papers you chose and, if foundations are kept, up
to two earlier ones (named landmarks first, by centrality). The topic and web prompts get a `<focus>`
line saying what was asked (path_intent v3, path_web_scout v4), and the select step's log shows the
focus and the year span picked.

### Topic shape: a story or a map (2026-12-13)
The topic step (path_intent v4) now analyses the request. One method, model or paper family ("R-CNN",
"PPO") is a **story**: why it came, how it works, its shortcomings, what improved it. It names
`focus_method` (the paper that introduced it), which always becomes an anchor, and the subtopics are the
parts of the story. A field or problem ("deep RL for robot control") is a **map**: foundations → each
family of approaches → recent work, with the subtopics being those families (3–6). New path has a
**Shape** override (Auto · Story of a method · Map of a field), saved in `input_json`.
- Selection: in a story, papers the method cites and papers that cite it get `STORY_BONUS` in the fill.
- Stages (`order.shape_stages`, always contiguous spine cuts, so reading order and prerequisites are
  untouched): a story is before the method · the method · after it; a map starts a new stage where the
  spine moves to another family (each paper's closest subtopic), merged down to at most one stage per
  family plus one. Paths built before shapes keep "a new stage at each anchor".
- path_pedagogy v4 gets the shape, the method and each stage's purpose: a story's later papers say which
  shortcoming they fix; a map's stage summaries say how the family differs from the others.
- A map's spine is reordered before it is cut: first the foundations (spine papers that two or more
  families build on directly, plus what they build on), as a stage named for no family; then each
  family's papers together, prerequisites first, the family whose next paper is oldest going next.
  Before, the spine ran in time order and side-by-side families alternated (seen live: VLA part I,
  world-action part I, VLA part II, ...) and the foundations stage carried a family label.
- In a map, a side paper joins the stage of its own family when the reading order allows (after every
  spine paper it builds on, before any it leads to). Before, every recent side paper hung off the last
  spine paper, so the last stage became a catch-all (seen live: Octo and Open X-Embodiment under
  "Legged locomotion").
- Each map stage saves its family (`stages_json[i].approach`). The path page lists the families with
  **Go deeper** (active paths), which builds a child path about that family with the same recency
  choice; Extend → Go deeper on a stage does the same.

### Path builder roles (2026-12-13)
The Path builder role is split for control on Preferences → Agent roles: **Path · topic & checks**
(path_intent, path_survey_check), **Path · concepts** (path_concepts, path_concept_merge, the slowest
step) and **Path · stage notes** (path_pedagogy). Each, left unset, uses the Path builder's provider
(`registry.PARENT_ROLE`, `routed_id`), then the default, so existing setups are unchanged. The web step
stays under Data sources → Search with; open problems stays on Path builder. `GET /routing` returns
`parents` so the page can say "Same as Path builder (…)".

### Testing rules (2026-12-13)
Tests check behaviour and rules, not exact output: no pinned sentences, spines or snapshots unless the text is
the contract (an external request body, a security property, an error the user must see). Each test must fail
when the behaviour it guards is broken; new and rewritten tests were checked by mutating the code. Real bugs
found by tests are pinned as strict xfails (`it.fails` in the frontend) until fixed.
