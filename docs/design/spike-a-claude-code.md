# Spike A: Claude Code (and friends) as a pydantic-ai model

**Question.** Can a Claude Code subscription drive PaperPath's agents reliably, given the tool
calls, nested structured output, streaming and conversations they need? How do the local options
compare?

**Verdict.** **Yes for Claude Code.** It passed 150/150 trials. Medians were 2.5–5.5 s for plain replies and
7–14 s for tool + structured calls (p95 under 19 s). ~~It is the recommended default provider for every
role.~~ (Superseded: see Decisions §1.) **Small Ollama models are not good enough** for structured extraction or grounded Q&A. Keep them
as an offline fallback for plain-text roles only, labelled "limited". **Codex was not testable**: this
machine's Codex CLI is logged in with an API key, not a ChatGPT account (see "Codex" below).

## How ClaudeCodeModel works (`backend/paperpath/llm/claude_code.py`)

| Concern | Approach | Verified by |
|---|---|---|
| Lockdown | `tools=[]` (no Bash/Read/Edit/Web), `setting_sources=[]`, `strict_mcp_config`, `permission_mode="dontAsk"`, fixed empty cwd `~/.paperpath/claude-cwd` | `test_lockdown_options`; the live init message lists only `StructuredOutput` + our MCP tools |
| Tools | The agent's function tools are exposed through an in-process MCP server. Calls run through pydantic-ai's own ToolManager (`wrap_validation_errors=False`), so validation, ToolCallBudget and UntrustedContent still apply | `test_tool_bridge_and_native_output`; the live trace shows `<tool_result>` wrapping and `usage.tool_calls=3` |
| Structured output | Native: CLI `output_format` JSON schema → `structured_output`. Profile `default_structured_output_mode="native"` | `probe_structured` passes in every run |
| History | Replayed into the prompt; PaperPath's ConversationStore stays the source of truth (no CLI session resume) | `test_render_history_replay` |
| Streaming | `include_partial_messages` text deltas → `StreamedResponse`. Structured output arrives as one final chunk | `test_streaming_text_deltas` |
| Concurrency | Module-wide semaphore of 2 CLI processes | — |
| Usage / cost | `ResultMessage.usage` → `RequestUsage` (incl. cache read/write); `total_cost_usd` in `provider_details` | spike tables |

A lesson from building it: a bridged tool call must not use pydantic-ai's default
`wrap_validation_errors=True`. That mode records the failure against the *run step*, and the agent
graph then re-issues the whole model request, which burns the retry budget three times over. Nested
dispatch returns the raw error text to Claude instead, and `max_turns` bounds the loop.

## Results

Probes, run one at a time: **ping** (plain-text echo), **structured** (read the fixture paper via
tools, then return nested `ProbePaperFacts`; it must get title, year and author right), and **tools**
(multi-tool grounded Q&A; it must call ≥1 tool and answer correctly).

### Dry pass: 10 runs × 3 probes × 3 providers

| provider | probe | pass | errors | p50 ms | p95 ms | tools/run | cost $ |
|---|---|---|---|---|---|---|---|
| claude_code | ping | 10/10 | 0 | 2553 | 3090 | 0 | 0.0029 |
| claude_code | structured | 10/10 | 0 | 6834 | 9536 | 2 | 0.1167 |
| claude_code | tools | 10/10 | 0 | 7176 | 7863 | 3 | 0.1013 |
| ollama:qwen3:1.7b | ping | 10/10 | 0 | 1255 | 2458 | 0 | — |
| ollama:qwen3:1.7b | structured | 0/10 | 0 | 21989 | 22998 | 4 | — |
| ollama:qwen3:1.7b | tools | 7/10 | 0 | 6551 | 13505 | 0.8 | — |
| ollama:qwen3.5:0.8b | ping | 0/10 | 10 | — | — | 0 | — |
| ollama:qwen3.5:0.8b | structured | 0/10 | 10 | — | — | 0 | — |
| ollama:qwen3.5:0.8b | tools | 10/10 | 0 | 7442 | 15566 | 2.5 | — |

Cost is the CLI's reported equivalent API cost. On a subscription it counts against usage limits,
not money.

### Full pass: Claude Code, 40 runs × 3 probes

| provider | probe | pass | errors | p50 ms | p95 ms | tools/run | cost $ |
|---|---|---|---|---|---|---|---|
| claude_code | ping | 40/40 | 0 | 5499 | 6970 | 0 | 0.0143 |
| claude_code | structured | 40/40 | 0 | 12148 | 16772 | 2 | 0.4597 |
| claude_code | tools | 40/40 | 0 | 14071 | 18987 | 3 | 0.3806 |

**120/120 passed** (150/150 including the dry pass). Latency was about 2× the dry pass, with the same
code and prompts. The full pass ran later in the day, so this is most likely backend load. Plan UX for a
p95 of roughly 7 s for chat replies and 19 s for tool-using answers: stream text, and show tool activity
("reading page 2…") while waiting.

## Failure modes seen

- **qwen3:1.7b, structured, 10/10 wrong.** The JSON is valid and well-formed, but the year is wrong
  (2023 instead of the 2016 printed on page 1). That is the worst kind of failure for PaperPath: plausible
  and unfaithful. It also skips tools on grounded questions (0.8 calls/run) and answers from priors.
- **qwen3.5:0.8b.** It thinks past any reasonable token cap on trivial prompts (ping fails even at 1024
  output tokens) and loops on tool calls until it hits the request limit on structured output.
- **Probe wording matters for small models.** The first ping prompt said "the word inside the question
  tags", and qwen3:1.7b read that as the grammatical *question tag* and answered "is". The probe now
  names the `<question>` element explicitly (probe_ping v4).

## Codex

`OpenAICodexModel` (pydantic-ai) needs the Codex CLI's ChatGPT-account login (OAuth `tokens` in
`~/.codex/auth.json`). This machine is logged in with `auth_mode: apikey`, which is not a
subscription, so there is nothing to drive. PaperPath reads only the non-secret fields of auth.json,
explains this in Preferences → Providers and in `paperpath doctor`, and suggests either
`codex logout && codex login` (choose ChatGPT) or adding an OpenAI API-key provider. **To finish this
part of the spike: log in with ChatGPT, then run `paperpath spike run -p codex --runs 10`.**

## Decisions

1. ~~Claude Code is the default provider for all roles when `claude` is installed.~~ **Superseded 2026-12-01.** Anthropic's Agent SDK docs say third-party apps may not offer claude.ai login without approval. Claude Code stays available, but it is never the default and always shows a terms warning. An API key is the recommended default. The results above remain valid as engineering data.
2. The provider **Test** shows "connected" and "full capability" separately. A model that passes the
   ping but fails tools + structured output is shown as *limited*, not *broken*.
3. Ollama stays supported (generic OpenAI-compatible path) but isn't recommended for `quiz`,
   `grader`, `path_builder` or `reader_qa` with models under ~7B. A larger local model (e.g.
   `qwen3.5:4b`, which is already pulled) is worth a later run: `paperpath spike run -p ollama:qwen3.5:4b`.
4. Open: Codex numbers (needs a ChatGPT login).

Raw data: `docs/design/spike-a/dry/*.json`, `docs/design/spike-a/*.json`.
