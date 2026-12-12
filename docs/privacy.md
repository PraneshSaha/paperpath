# Privacy: what leaves your machine

PaperPath runs on your computer. The server listens on 127.0.0.1 only, every API call carries a token
that changes with each launch, and your library, notes, highlights, quiz answers, exercises and streak
live in one SQLite file in the data folder (`paperpath doctor` prints where). There is no telemetry, no
analytics and no account.

Some features need the network. This page lists each one: what is sent, to whom, and when.

## Every outbound connection

| Where | When | What is sent |
|---|---|---|
| **Your AI provider** (Anthropic, OpenAI, Google, DeepSeek, OpenRouter, Ollama, or the Claude Code / Codex CLIs) | When an agent runs: building a path, Ask, quizzes, explanations, exercises, open problems, the Socratic debate | The prompt for that task: the topic, the paper text it needs (titles, abstracts, the passage you're asking about), your question or answer. Ollama stays on your machine. With the CLIs, the CLI sends it under its own terms. |
| **Your AI provider's web search** | Building a path, only when Preferences → Data sources → *Web search when building a path* is on (the default) **and** a provider you added has its own web search (DeepSeek `deepseek-flash`, Anthropic or OpenAI API keys): the one you pick under *Search with*, or (Automatic) the one routed to the path builder, or else the first other one that can, default first | To that provider only: the topic you typed and the topic step's summary of it (title, search query, subtopics, landmark titles). The provider runs the searches on its own search engine and reads the pages; PaperPath receives paper titles only, and checks each against OpenAlex or Semantic Scholar. Turn the switch off and nothing goes to a web search. Ollama and the CLIs never search the web. |
| **Semantic Scholar** (`api.semanticscholar.org`) | Building a path and looking up papers, **only if you saved a Semantic Scholar key** | Search terms from your topic (including the searches the path builder's model chooses), paper IDs, and your S2 API key. |
| **OpenAlex** (`api.openalex.org`) | Building a path and looking up papers when no Semantic Scholar key is saved; citations ("who cites this") always | Search terms (including the searches the path builder's model chooses) and paper IDs, plus your email if you saved one (OpenAlex's "polite pool"). |
| **arXiv** (`export.arxiv.org`) | arXiv search, building a path, PDF downloads | arXiv IDs and search terms. |
| **Open-access PDF hosts** | Downloading a paper's PDF | A normal download of the URL Semantic Scholar or OpenAlex lists for it. |
| **PyPI** (`pypi.org`) and the package mirrors `uv` uses | Creating an exercise's Python environment | Package names and versions. |
| **Dataset hosts** (torchvision mirrors, Hugging Face) | When you pick a dataset subset for a level-3 exercise | A normal dataset download, done by the exercise's own environment. |
| **Your SSH hosts** | Runs on a host you added | The exercise's files, its hidden tests, the dataset subset you picked, and the package list. Results, logs and TensorBoard files come back. |
| **RunPod** (`api.runpod.io`) and the pod it rents | RunPod runs, and the leftover-pod check at start-up | Your RunPod API key, the pod's settings (GPU, image, a deadline), then the same files an SSH host gets. A pod also downloads `uv` from `astral.sh` if its image lacks it. |

Nothing else connects out. If you never add a provider, a key or a runner, PaperPath works offline
for papers already in your library.

## What never leaves

- Your notes, highlights, flashcards and review history.
- Your streak, points and quiz scores.
- Your API keys, except each one to its own service (the RunPod key to RunPod, and so on).
- Files outside the exercise's own folder. Exercise runs get a fresh folder and an environment with no
  API keys in it.
- Your email, except to OpenAlex if you saved it there.

## Where secrets live

API keys are kept in your operating system's keychain (macOS Keychain, Windows Credential Locker, or
Secret Service on Linux), never in the database or a config file. The app shows only a masked hint
(`…a1b2`), and no API returns a stored key. To remove a provider or Semantic Scholar key, use its Remove
button in Preferences. Any key can also be removed by deleting its "paperpath" entry in your keychain
app.

The SSH runner uses your own `ssh` setup (keys, `~/.ssh/config`, known hosts) and never asks for or
stores a password. For RunPod, PaperPath makes its own key pair in the data folder (`runpod/id_ed25519`).
Pods get only its public half.

## Logs

Logs stay in the data folder. They record what happened (a job started, a run failed), not your text.
Keys and tokens are masked before anything is logged.
