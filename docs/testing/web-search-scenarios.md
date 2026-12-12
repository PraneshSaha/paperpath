# Path-builder search scenarios

Run by Claude in a **headed** browser (agent-browser) on a throwaway home through
`scripts/scenarios/web.sh <section>`, in the order `up W O Z down`. Results go to
`docs/testing/web-search-results.md`.

**Setup** (`web.sh up`)
- A fresh `PAPERPATH_HOME`, dev mode, port 7917.
- `PAPERPATH_SCHOLAR=synthetic`: the offline object-detection world, served as OpenAlex. It has no arXiv.
- A file-backed test keyring.
- The **Fake planner**. Its model reports a native web search, like DeepSeek `deepseek-flash` or an
  Anthropic/OpenAI key, so the web step runs. Its scripted web finds are four papers: three are in the
  world and one ("A field guide to imaginary detectors") exists nowhere. Its topic step calls
  `search_papers` once before answering.
- **Live (section O):** local Ollama `qwen3.5:4b` is routed to the path builder. Nothing leaves the
  machine, and no API key is used.

| ID | Checks |
|---|---|
| W1 | Data sources has a "Web search when building a path" card: on by default, naming the provider that will search, and saying finds are matched to real records |
| W2 | The topic step searched the paper database before answering, and the build log lists the searches |
| W3 | A "Search the web" step names the provider and the papers it recommended |
| W4 | Web finds are matched to real records: 3 of 4 matched, and the made-up one is named and left out |
| W5 | The draft is built, and the made-up paper is nowhere in it |
| W6 | The switch turns it off, and that survives a reload |
| W7 | With it off, the web step says "Skipped:" and why, and the build still completes from OpenAlex and arXiv |
| W8 | The topic step still searches with web search off |
| W9 | With the path builder routed to Ollama (no web search), the card says the Fake planner you also added runs the search for it |
| W10 | A build on a fake provider without web search: the log says the Fake planner searched the web for it |
| W11 | The search ran on the Fake planner; the topic, concept and pedagogy steps ran on the routed provider (agent runs table) |
| W12 | *Search with* lists Automatic plus only the providers that can search (not Ollama, not the no-web fake) |
| W13 | A picked provider survives a reload, and the card says it runs the search because you chose it |
| W14 | The build log says the search ran on your choice |
| O1 | Live (Ollama): the topic step runs on a real model, which chooses its own searches |
| O2 | Live (Ollama): Ollama has no web search. The first run, before the fallback existed, logged "Skipped". The script now expects the Fake planner to search for it |
| Z1 | No page errors |
| Z2 | No key-like strings in the server log |

Not run here: a live web search. It needs your DeepSeek (or Anthropic/OpenAI) key. What DeepSeek
receives is pinned by `tests/backend/pathbuilder/test_web_search.py`, which checks the exact request
body.
